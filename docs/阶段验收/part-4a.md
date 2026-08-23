# Part 4A 业绩预期差模块自检报告

> 日期：2026-08-23
> 基线：`part-3-complete-r3` / `ccfe592`
> 范围：只实现 4A，不实现 4B DCF/SOTP

## 1. 结论

P4A-1 至 P4A-8 已实现。确定性规则负责 actual/consensus 的幅度与方向；AI 只能产出逐数字可回溯的未确认草稿。A 股始终使用降级版，预期差权重为 0，代码层拒绝把该因子送入 Signal Score。

## 2. 交付映射

| 交付物 | 状态 | 实现 |
|---|---|---|
| P4A-1 | PASS | `src/earnings/calendar.py` 读取既有日历并划分发布前 7 天、发布日、发布后 3 天；准备包可承载一致预期、最近 8 次记录、当前分数和上次研究结论 |
| P4A-2 | PASS | `src/earnings/beat_engine.py` 纯算术判定营收和利润，AI 不参与 |
| P4A-3 | PASS | `src/earnings/extractor.py` 对摘要和结构化事实逐数字/逐原文片段校验，失败即拒绝；所有内容默认 `ai_draft=true` |
| P4A-4 | PASS | `src/earnings/quadrant.py` 完整版与降级版分开，两个对角线自动高亮 |
| P4A-5 | PASS | `src/gates/gate4.py` 实现六条 BLOCK 与一条 guidance DEGRADE 规则 |
| P4A-6 | PASS | T1、T2B、T7、T10A 恢复规范中的 US/HK 预期差权重；CN 为 0；其他模板不启用 |
| P4A-7 | PASS | `tests/test_part4a_earnings.py` 覆盖核心契约与市场边界 |
| P4A-8 | PASS | 本报告含主动声明与复现证据 |

## 3. 验收结果

| 编号 | 结果 | 证据 |
|---|---|---|
| G1 | PASS | 保存的 Finnhub `stock/earnings` 原始响应抽样 10 只，surprise 幅度与方向 10/10 一致；逐行见 `part-4a-g1-finnhub.json` |
| G2 | PASS | US/HK 按单项基准标记完整/降级；无基准单项 `label=null`；GATE-4 同时阻断无基准或降级版中的 beat/miss |
| G3 | PASS | 所有 CN 模板预期差权重为 0；手工调用 `earnings.expectation_gap.v1` 直接抛 `DisabledFactorError` |
| G4 | PASS | 构造原文 11.5%、摘要 12.5%，`UntraceableNumberError` |
| G5 | PASS | 每条 `EarningsAssessment` 必带 `完整/降级`；GATE-4 再校验市场版本 |
| G6 | PASS | beat engine 不接收模型或文本输入；只对两个 `Value` 做确定性计算；AI 草稿包含判定词会被拒绝 |
| G7 | PASS | BEAT+跌、MISS+涨自动 `high_priority=true`；降级近似象限独立标记 |
| G8 | PASS（见限制） | 独立临时虚拟环境执行全套测试通过；全新依赖解析因 DNS 不可用未完成，使用当前锁定依赖的离线副本复现 |

本机与隔离环境均收集 144 项测试：143 passed，1 个私人名单 live 测试按设计 skipped。

## 4. GATE-4 留痕

离线 Finnhub 10 股算术回放生成报告 `GATE-4-20260823T040521.321613Z-6bbdaa5f2b3c`：7 条领域规则及 14 个契约字段全部通过。GATE-4 设计为 `requires_human=true`，因此报告仍为 `awaiting_human=true`，未伪造人工确认。

## 5. 权重恢复

| 模板 | US | HK | CN |
|---|---:|---:|---:|
| T1 半导体与电子硬件 | 25% | 10% | 0% |
| T2B 已盈利制药 | 20% | 10% | 0% |
| T7 互联网与软件 | 25% | 15% | 0% |
| T10A 品牌消费 | 15% | 15% | 0% |

T2A、T3、T4、T5、T6、T8、T9 及 T10B 不在既有规范的预期差权重槽位内，本轮未自行扩展。

## 6. 主动声明

1. G1 使用阶段 0 已保存的 Finnhub 响应做离线算术回放，不是 2026-08-22 的实时接口可得性测试，也不验证真实披露时间；报告文件明确标注该范围。
2. G1 验证的是 Finnhub EPS actual/estimate；营收一致预期没有用 EPS 结果冒充，仍须由正式数据接入逐项提供。
3. 未接入真实 LLM provider。本轮实现的是 LLM 输出契约、数字回溯校验、草稿状态与人工确认边界；这避免在没有原文和凭证时制造摘要。
4. 指引方向对象支持 AI 提议和人工确认，但没有把任何真实公司的指引标为已确认。
5. 前端不同底色和“未确认”视觉不在 Part 4A 交付清单内；后续前端必须直接使用 `ai_draft` 与确认字段，不得自行推断。
6. 四象限按营收、利润或经人工确认的指引分别计算；本轮不发明未经任务书定义的“整体财报分数”。
7. 基线标签已存在，但其 r3 报告仍记载 GE/SMH F6 网络覆盖缺口。本轮没有填补或掩盖该缺口。
8. 全新虚拟环境的在线依赖安装因 DNS 解析失败；隔离测试环境通过离线复制当前已锁定依赖建立。该简化不等同于验证未来依赖解析。
9. 未调用 Yahoo `quoteSummary`，未实现 4B，未创建 Codex 定时任务，未让 AI 触发决策。

## 7. 停止点

本轮停止在 Part 4A。GATE-4 的运行报告等待人工确认；不进入 4B。
