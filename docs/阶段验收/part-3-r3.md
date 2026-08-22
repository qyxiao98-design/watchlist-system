# Part 3 r3 / v6 阶段 2 自检报告（F6 阻断）

> 日期：2026-08-22
> 阶段 1 基线：`part-3-complete-r2` / `6192a80`
> 结论：名单接入、裁决与 GATE-0 已完成；新增港美行情覆盖 0/2，F6 未达 95%，因此不得打 `part-3-complete-r3`。

## 1. 名单结果

GATE-0 报告 `GATE-0-20260822T084503.859512Z-5b80e7e05a15` 的 9 项检查通过，并由 QY 完成两阶段确认。活跃池由 194 增至 200：股票 186、ETF 7、指数 5、期货 1、CRYPTO 1；无移出。

新增 6 个活跃标的：`600362.SH`、`002653.SZ`、`000603.SZ`、`GE`、`SMH`、`BTC-USD`。SpaceX 只进入 `non_tradable_watch`，不在可交易活跃池。

## 2. F1-F6

| 编号 | 结果 | 证据 |
|---|---|---|
| F1 | PASS | ZESONG 解析器支持 `HK2259→2259.HK`、`135.1HK→135.1/HKD`；价格为 `watchlist_excel/T3`，事实层写入会被拒绝 |
| F2 | PASS | `513120`、`002475`、`603667`、`600362`、`002653`、`000603` 的交易所推断全部进入 GATE-0 E 区 |
| F3 | PASS | SpaceX 为 `non_tradable_watch`、`scoring_eligible=false`，无替代代码 |
| F4 | PASS | `BTC-USD` 为 `asset_type=CRYPTO`；路由结果为 REFERENCE_ONLY，不参与股票评分 |
| F5 | PASS | 关注人顺序固定为 `AUG / SHEN / WU / ZESONG / XIAO`，单元测试通过 |
| F6 | **FAIL** | GE、SMH 日线与现价均为 `DATA_UNAVAILABLE`，覆盖 0/2，低于 95% |

完整测试为 122 passed、1 个私人名单 live 测试在默认环境跳过；显式提供四份名单路径后，两项 live 验收均通过。

## 3. 数据与状态

- 新增 3 只 A 股的日线与现价增量抓取均返回 `DATA_UNAVAILABLE`，状态为 `PENDING_BACKFILL / akshare_network_unavailable`。
- GE、SMH 的 Yahoo chart 日线与现价均返回 `DATA_UNAVAILABLE`，状态为 `PENDING_BACKFILL / market_data_network_unavailable`。
- BTC-USD 已有本地历史数据，作为 T8 景气度参考。
- 活跃池共 29 只 `PENDING_BACKFILL`：阶段 1 的 24 只，加本阶段 5 只。
- 新增 5 个股票/ETF 的官方实体身份因 DNS 不可用而缺失，已在 GATE-0 预演中逐只列出；身份发生变化仍保持阻断规则。

## 4. 评分复核

市场数据日 2026-08-21：200 个标的全部生成平衡明细账，GATE-2 13/13、GATE-3 11/11。GE 已路由至最接近的 T4；SMH 与 BTC 为参考资产。

- 有效口径 D12：102/102，100.00%。
- 全口径 D12：125/130，96.15%。
- 待补、负利润和历史不足仍逐项列出，没有用 0 分填补。

## 5. 原始文件与受控输入声明

本机未找到原始 `watchlist.xlsx` 或 XIAO Excel。ZESONG 的 7 个成员、名称及格式样例来自用户已批准的 v6.0 指令，并以 `tests/fixtures/ZESONG.xlsx` 作为可复现受控输入；`135.1HK` 只用于解析测试。XIAO 名单来自《名单冲突裁决记录 005》的版本化配置。

这保证名单结果可复现，但不等同于保存了原始 Excel 文件。原文件到位后仍须做逐行哈希/内容比对；任何差异重新进入 GATE-0。

## 6. 主动声明

1. 当前环境 DNS 仍不可用；没有填充 GE、SMH 或 3 只 A 股的缺失行情、财务或身份。
2. SMH 仅跟踪 ETF，不展开成分股；GE 默认解释为 GE Aerospace，两项均在预演高亮并随 GATE-0 确认。
3. ZESONG 价格快照未写入 `fact_values`，未进入估值或 Signal Score。
4. CRYPTO、ETF 和非交易观察标的均不进入股票评分。
5. GATE-0 对“缺身份”采用显式非阻断展示；对“身份变化”仍阻断。该行为符合 v6.0，但属于相对旧闸门的规则调整。
6. 未调用 Yahoo `quoteSummary`，未实现阶段 3 或 Part 4，未创建自动任务。
7. 因 F6 未达标，不创建 `part-3-complete-r3` 标签。

## 7. 恢复条件

网络恢复后只需对 GE、SMH 重跑新增港美行情回填；两只均成功时 F6=100%，随后补齐 5 个实体身份、复跑完整测试与 GATE-0，并再次形成 r3 自检报告。当前停止在阶段 2，不进入阶段 3。
