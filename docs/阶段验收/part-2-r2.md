# Part 2 外部审核修正版自检报告

> 修订范围：Part 2 测试可复现性与审计可读性
> 基线标签：`part-2-complete`
> 目标标签：`part-2-complete-r2`
> 执行日期：2026-08-16
> 状态：`READY_FOR_EXTERNAL_REVIEW`

## 1. 范围声明

本轮仅处理外部审核提出的 P0、P1-1、P1-2，不进入 Part 3，不修改评分、估值、前端或投资建议逻辑。Part 2 原有 B1-B14 数据验收结论保持不变。

## 2. P0 测试可复现性

### 2.1 可移植输入配置

- `config/universe.yaml` 不再保存用户绝对路径。
- 私人输入目录由 `WATCHLIST_INPUT_DIR` 提供；SHEN/WU 文件名在配置中保持相对路径。
- 未设置环境变量时，默认查找仓库根目录下的 `inputs/`。
- `.env.example` 增加 `WATCHLIST_INPUT_DIR=inputs` 示例，不包含真实目录或个人数据。
- `UniverseBuilder(input_dir=...)` 支持测试和工具显式注入输入目录。

### 2.2 脱敏 Excel fixtures

`tests/fixtures/SHEN.xlsx` 与 `tests/fixtures/WU.xlsx` 只包含虚构名称和格式样例，覆盖：

- Wind 后缀：`MSFT.O`
- 港股裸数字：`700 → 0700.HK`
- 指数：`000001.SH`、`N225.GI`
- 期货：`LC.GFE`
- ETF：`513120.SH`、`SQQQ`
- 别名、归档、重复行、跨关注人合并和 A/H/ADR 映射

fixture 不含真实持仓、成本、研究判断或私人关注关系。

### 2.3 单元测试与 live 测试分离

- 纯单元测试全部使用脱敏 fixtures。
- 真实 143 只名单基线测试标记为 `@pytest.mark.live`。
- 私人 Excel 不存在时，live 测试明确 `SKIP`，并提示设置 `WATCHLIST_INPUT_DIR`。
- 输入文件缺失时，`UniverseBuilder` 返回两条 `readable=false` 文件状态，错误明确为 `FileNotFoundError`；不再由下游空字典触发无关 `KeyError`。

## 3. P1-1 GATE-6 报告指针

原 GATE-6 报告末尾已追加确认记录指针：

`confirmations/GATE-6-20260816T025620.664910Z-c3415d96369f.json`

确认事实仍保存在独立、只增不改的 confirmation 记录中。原报告正文与 `Confirmed by: pending` 历史内容未覆盖；新增指针使阅读者可以直接定位最终确认状态。

## 4. P1-2 依赖缺失提示

根目录新增 `conftest.py`，在测试会话启动、模块收集之前检查 DuckDB 与 PyArrow。缺失时输出：

```text
ERROR: Missing required test dependencies: duckdb>=1.3,<2.0, pyarrow>=18,<26. Install them with: python -m pip install -r requirements.txt
```

实测退出码为 4，不再显示“ImportError while loading conftest”或依赖模块堆栈。

## 5. 测试结果

### 5.1 本机环境

- 输入：`WATCHLIST_INPUT_DIR` 指向本地私人 SHEN/WU 文件目录。
- 结果：`73 passed`。
- live 名单基线：实际执行且通过，未跳过。

### 5.2 干净虚拟环境

- 新建独立 Python 3.13.3 虚拟环境，从 `requirements.txt` 完整安装依赖。
- 环境中未设置 `WATCHLIST_INPUT_DIR`，不可访问私人名单。
- 结果：`72 passed, 1 skipped`。
- 唯一跳过项为明确标记的真实名单 live 测试；所有纯单元测试均通过。
- 关键依赖：DuckDB 1.5.5、PyArrow 25.0.1。

### 5.3 缺失依赖模拟

- 新建仅安装 pytest 的最小虚拟环境。
- 结果：退出码 4，输出单行缺失依赖及安装命令，无 ImportError 堆栈。

## 6. 安全与质量检查

- 私人 Excel 仍由 `.gitignore` 和提交前扫描器统一拒绝。
- 安全规则只对白名单中的 `tests/fixtures/SHEN.xlsx`、`tests/fixtures/WU.xlsx` 开放，并校验固定 SHA-256；路径正确但内容被替换也会阻止提交。任何其他 `.xlsx` 继续被拒绝。
- fixture 白名单、Git ignore 例外和 GATE-6 指针均有自动化回归测试。
- Python 编译检查与 `git diff --check` 通过。
- 暂存快照凭证扫描通过。

## 7. 主动声明

1. **二进制测试文件例外**：全局安全规则原先拒绝所有 `.xlsx`。为满足外部可复现测试要求，本轮仅开放两个固定路径、固定 SHA-256 的合成 fixture；这是窄范围例外，不是对个人 Excel 的普遍放行。
2. **live 测试不属于跨机器硬门槛**：干净环境没有私人名单时会跳过 1 项；可移植代码闸以全部纯单元测试通过为准。设置合法输入目录后，live 测试仍可验证真实 143 只基线。
3. **环境变量需由运行环境提供**：`.env.example` 仅作示例，系统不会读取或提交真实 `.env`；launchd 或终端运行时必须显式提供 `WATCHLIST_INPUT_DIR`，或将私人文件放入被 Git 忽略的 `inputs/`。
4. **确认指针是追加内容**：原 GATE-6 confirmation 中的 Markdown SHA-256 对应追加指针前的原报告正文。报告正文未被改写，但整个文件在追加指针后的哈希自然变化；confirmation JSON 与原始历史内容均未修改。
5. **未进入 Part 3**：本轮没有新增派生指标、评分因子、估值模型、API 或前端功能。

## 8. 结论

外部审核提出的三个阻断项均已修正并形成回归测试。r2 代码闸报告 `GATE-6-20260816T035407.968038Z-c95905c31c2d` 为 11/11 通过，保持 `awaiting_human=true` 等待外部审核确认。代码可标记为 `part-2-complete-r2` 供外部复核；复核前停止继续开发。
