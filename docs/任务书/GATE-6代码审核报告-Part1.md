# GATE-6 代码审核报告 · Part 1

> **审核对象**:`qyxiao98-design/watchlist-system` @ `part-1-complete`
> **审核方式**:完整克隆,逐文件阅读,本地运行测试套件
> **审核日期**:2026-08-15
> **结论**:**有条件通过 —— 需修正 P0 项后复核**

---

## 0. 总体评价

框架质量高于预期,三处做得特别对:

1. **`Value` 的 `__post_init__` 校验彻底。** 拒绝 `bool`、拒绝非有限数、强制 `fetched` 带时区、强制 `as_of` 是 `date` 而非 `datetime`——最后这一条尤其专业,避免了时点语义被时间戳污染。
2. **`CheckResult.__post_init__` 强制了"通过必须是 DATA_AVAILABLE、失败必须是失败类"**,从类型层面堵死了 G-7 被绕过的可能。
3. **`config/sources.yaml` 把 T1 源(SEC EDGAR、HKEXnews、巨潮)配成了 primary,Yahoo 降为 fallback**,而且 `blocked_sources` 明确登记。这正是阶段 0 的教训被正确吸收。

实测:26/26 测试通过;54 个公开文件中无凭证、无数据文件、无 Excel。

---

## P0 · 必须修正后复核

### P0-1 【严重】行业模板分类被整体替换,且未在自检报告中声明

**现状**:

```
仓库实际:  T1 semiconductor / T2 internet_platform / T3 software_cloud /
          T4 industrial_automation / T5 healthcare_medtech / T6 consumer /
          T7 financials / T8 resources_chemicals / T9 utilities_energy /
          T10 real_assets_transport
```

这是一套通用行业分类,与《行业因子模板规范 v1.0》定义的十类不一致。规范中的十类是从用户 145 只实际持仓归纳的:

| 编号 | 规范定义 | 名单中数量 | 当前状态 |
|---|---|---|---|
| T1 | 半导体与电子硬件 | ~20 | 名称吻合 |
| T2 | 生物科技与制药(**须分未盈利/已盈利两档**) | ~18 | **被吞入 healthcare_medtech,分档丢失** |
| T3 | 有色金属与矿业 | ~12 | 错位至 T8 |
| T4 | 新能源制造 | ~10 | 缺失 |
| T5 | 电力与公用事业 | ~8 | 错位至 T9 |
| T6 | 金融 | ~8 | 错位至 T7 |
| T7 | 互联网与软件 | ~14 | 拆成 T2/T3 |
| T8 | **数字资产关联** | **7** | **完全缺失** |
| T9 | **未盈利前沿科技** | ~8 | **完全缺失** |
| T10 | 消费与零售(农牧须归周期框架) | ~8 | 部分保留,农牧规则丢失 |

**影响评估:**

- **T8 缺失最严重。** COIN / MSTR / MARA / CLSK / BMNR / SBET / CRCL 共 7 只,其中 SBET 占用户组合 21.9%。该类标的必须关闭全部传统估值因子,改用 mNAV 溢价率、每股含币量、融资结构;若归入 financials 或 software 模板,评分结果无意义且方向可能相反。
- **T9 缺失。** 小马智行(2026.HK)、PONY、HSAI、LAZR、OUST 等未盈利标的会被套用盈利类估值。
- **T2 分档丢失。** 港股 53 只中有 11 只净利润为负(阶段 0 已列明清单),基本为 18A 生物科技。未盈利档必须使用"现金跑道 + 管线里程碑"框架,与已盈利档完全不同。
- **周期股规则丢失。** 规范中最重要的一条——"周期股必须关闭 PE 和 PEG"——依附于 T3 有色矿业与 T10-B 农牧,当前分类下无处挂载。

**修正要求:**

1. 按《行业因子模板规范 v1.0》重建十个模板文件,文件名与 `industry` 字段均须与规范一致
2. T2 与 T10 需体现子档结构(`T2A_biotech_preprofit` / `T2B_pharma_profitable`;`T10A_brand_consumer` / `T10B_agriculture_cyclical`)
3. 在 `_base.yaml` 中新增 `disabled_factors` 字段位,供 Part 3 声明各模板必须关闭的因子
4. 新增 `config/factors/README.md`,说明分类依据来自实际持仓归纳,不得替换为通用行业分类

**流程要求(比修正本身更重要):**

任何对既定规范的偏离——包括分类口径、命名体系、字段语义——**必须在自检报告的"主动声明"章节单列**,不得仅以"空模板"一笔带过。空模板不构成风险,分类口径被替换才是风险,因为后续部分会照此填充并锁死。

---

### P0-2 【严重】人工确认可与检查在同一次调用中给出,G-4 未被强制

**现状**(`src/gates/base.py`):

```python
def run(self, items, *, confirmed_by=None, executed_at=None) -> GateResult:
```

调用方可以在同一次调用中传入 `confirmed_by="user"`,即**在报告尚未生成、更未被人阅读之前就完成"人工确认"**。

这违反全局红线 G-4「危险动作先预演后执行」。以 GATE-0 名单闸为例,其存在的全部意义是:先出预演报告(将新增 X 只、移出 Y 只、Z 只代码冲突)→ 人看过 → 确认 → 才执行。当前实现中这三步可以坍缩成一次函数调用。

**修正要求 —— 拆为两阶段:**

```python
def run(self, items, *, executed_at=None) -> GateResult
    # 仅执行检查,产出带唯一 report_id 的结果并落盘
    # requires_human=True 时,awaiting_human 恒为 True,may_proceed 恒为 False

def confirm(self, report_id: str, *, confirmed_by: str, confirmed_at: datetime) -> GateResult
    # 必须引用一个已落盘的报告
    # 报告不存在则抛异常
    # 确认记录只增不改(G-5)
```

约束:
- `run()` **不再接受 `confirmed_by` 参数**
- `confirm()` 必须校验 `report_id` 对应的报告确实存在于磁盘
- 确认动作写入独立的确认记录,不修改原报告文件
- 补充测试:验证"未落盘报告无法被确认""同一报告重复确认被拒绝或留双记录"

---

### P0-3 美股行情缺少降级链,与阶段 0 已验证结论不符

**现状**(`config/sources.yaml`):

```yaml
us_daily_bars:
  primary: {source: yahoo_chart, tier: T3}
  fallback: []          # ← 空
us_current_price:
  fallback: []          # ← 空
hk_current_price:
  fallback: []          # ← 空
cn_current_price:
  fallback: []          # ← 空
```

港美股行情(合计 108 只,占 135 只股票的 80%)完全依赖 Yahoo `chart`,而该接口与已被判定 `BLOCKED` 的 `quoteSummary` 属同一家、同一套风控。

阶段 0 交叉校验中,备源已实测成功:

| 备源 | 实测 | 当前是否配置 |
|---|---|---|
| `akshare_sina_us` | 6/6 成功 | **未配置** |
| `akshare_sina_hk` | 7/7 成功 | 仅配在 `hk_daily_bars` |
| `mootdx` | 26/26 成功 | 仅配在 `cn_daily_bars` |

**修正要求:**

1. `us_daily_bars` / `us_current_price` 增加 `akshare_sina_us` 作为 fallback
2. `hk_current_price` 增加 `akshare_sina_hk`
3. `cn_current_price` 增加 `akshare_sina`
4. 在 `config/sources.yaml` 头部注释中注明:每条 fallback 的实测依据与验证日期

**原则**:阶段 0 已验证可用的备源必须预先配好。等主源断了再找备源,意味着断供期间系统完全不可用。

---

## P1 · 建议修正

### P1-1 代码异常被归类为 `DATA_UNAVAILABLE`

`GateCheck.evaluate()` 捕获全部异常并归为 `DATA_UNAVAILABLE`。Codex 已在自检报告中声明,但这与 G-7 的立意直接冲突:**代码 bug 被报告成"数据源不提供该字段"**——与阶段 0 中 `RATE_LIMITED` 冒充 `DATA_UNAVAILABLE` 是同一类错误,而那次差点让用户为一个不存在的问题付费。

**修正**:在 `FailureClass` 中新增 `CHECK_ERROR`,专用于检查器自身抛出的异常。该类失败必须触发告警,且不得计入数据覆盖率统计。

### P1-2 闸门报告中 `DATA_AVAILABLE: 0` 对读者构成误导

样例 GATE-6 报告中 4 项检查全部通过,但失败分类表显示 `DATA_AVAILABLE: 0`。因为 `failure_counts` 只统计失败项,而 `DATA_AVAILABLE` 永远为 0。

**修正**:失败分类表只列失败类,通过数单独用 `passed: 4 / 4` 呈现。报告是给人看的,不能让人困惑。

### P1-3 GATE-6 报告应可提交

`.gitignore` 中 `docs/gates/GATE-*/` 排除了全部闸门报告。业务闸门(GATE-0 至 GATE-5)的报告含运行数据,排除正确;但 **GATE-6 代码闸的报告是外部审核的证据链**,应当入库。

**修正**:改为排除 `docs/gates/GATE-[0-5]/`,保留 `docs/gates/GATE-6/`。

### P1-4 `.gitignore` 存在无效模式

末行 `/{backend*/` 为笔误,不构成有效 glob。若意在排除某目录,请写明确路径;否则删除。

---

## P2 · 记录备查

- `Value` 目前只能保护领域层边界,持久层与 API 尚未实现,无法在技术上阻止绕过。Codex 已声明。**Part 2 必须补充数据库写入契约测试,Part 5 必须补充 API 响应契约测试**,否则 G-2 在实际数据流中不成立。
- Git hook 依赖 `core.hooksPath` 本地配置,克隆者需手动启用。建议 Part 6 补服务端 CI 扫描作为第二道防线。
- 依赖使用范围约束而非锁文件,Part 6 补 lock。

---

## 复核标准

修正后重新打标签 `part-1-complete-r2`,并在自检报告中逐条对照:

| 编号 | 复核项 | 通过条件 |
|---|---|---|
| R1 | 十类行业模板 | 文件名与 `industry` 字段与规范完全一致;T2/T10 含子档;`_base.yaml` 含 `disabled_factors` 字段位 |
| R2 | 两阶段确认 | `run()` 不接受 `confirmed_by`;`confirm()` 校验报告存在性;新增测试覆盖两种拒绝场景 |
| R3 | 降级链 | 四条行情路由均有实测依据的 fallback,注释注明验证日期 |
| R4 | `CHECK_ERROR` | 枚举新增,检查器异常不再归为 `DATA_UNAVAILABLE` |
| R5 | 报告可读性 | 失败分类表不再出现恒零的 `DATA_AVAILABLE` |
| R6 | GATE-6 报告入库 | `.gitignore` 已调整,报告可提交 |
| R7 | **偏离声明** | 自检报告中主动列出本轮所有偏离规范之处,含 P0-1 的分类替换 |

**R7 是本次复核的重点。** 代码缺陷可以在审核中发现并修正,未声明的设计偏离则会静默传导到后续部分——本次 P0-1 若未被发现,Part 3 会照着错误的分类填满权重,届时返工成本是现在的十倍。

---

## 附:本次审核未发现的问题

以下项目实测通过,不需修正:

- 仓库中无凭证、无数据文件、无 Excel(54 个公开文件逐一确认)
- `.gitignore` 覆盖 `.env`、Parquet、DuckDB、SQLite、xlsx、本地原型目录
- pre-commit hook 的密钥正则覆盖 OpenAI / GitHub token / 私钥块 / 通用赋值式凭证
- 26 项测试在独立环境中复现通过
- `Value` 的六类元数据缺失均有失败测试
- 闸门三态动作(BLOCK / DEGRADE / FLAG)参数化测试通过
- `config/` 全部文件带 `config_version` 与 `effective_date`,符合 G-9
- 口径记录已迁移,状态标注为"等待 GATE-2 人工签字",未擅自视为已生效
