# 投研 Watchlist 系统

> 当前阶段：**Part 1 · 总纲与架构**
> 系统只输出可追溯的数据、评分与研究记录，不产出投资建议，也不自动交易。

这不是选股软件，而是一条投研流水线：股票代码进入系统后，依次完成名单确认、事实采集、指标计算、研究排序、深度研究和人工决策留痕。每层之间都有质量闸门；不合格的输入会被阻断、降级或标记。

## 架构总览

```mermaid
flowchart LR
    L0["L0 定名单"] --> G0{"GATE-0 名单闸"}
    G0 --> L1["L1 抓数据"]
    L1 --> G1{"GATE-1 事实闸"}
    G1 --> L2["L2 算指标"]
    L2 --> G2{"GATE-2 口径闸"}
    G2 --> L3["L3 打分排序"]
    L3 --> G3{"GATE-3 评分闸"}
    G3 --> L4["L4 深度研究"]
    L4 --> G4{"GATE-4 假设闸"}
    G4 --> L5["L5 决策留痕"]
    L5 --> G5{"GATE-5 决策闸"}
    CODE["每部分代码交付"] --> G6{"GATE-6 代码闸"}
```

数据与服务边界：

```mermaid
flowchart TB
    CFG["config/ 版本化参数"] --> PY["Python 3.11+ 核心流水线"]
    PY --> WH["Parquet + DuckDB 数据仓"]
    PY --> DB["SQLite WAL 业务库"]
    PY --> API["FastAPI"]
    API --> WEB["React + Vite + PWA"]
    JOB["launchd 本地任务"] --> PY
    TUNNEL["Cloudflare Tunnel"] --> WEB
    AI["可配置 LLM：只读、抽取、草稿"] --> PY
```

## 六层流水线

| 层 | 工序 | 核心问题 | 开发阶段 |
|---|---|---|---|
| L0 | 定名单 | 谁进池、谁出池 | Part 2 |
| L1 | 抓数据 | 数字从哪来、何时可得 | Part 2 |
| L2 | 算指标 | 派生口径是什么 | Part 3 |
| L3 | 打分排序 | 谁值得优先研究 | Part 3 |
| L4 | 深度研究 | 业绩是否超预期、估值假设是什么 | Part 4 |
| L5 | 决策留痕 | 人为什么做出当时的决定 | Part 5 |

## 七道闸门

| 闸门 | 位置 | 失败动作 | 人工确认 |
|---|---|---|---|
| GATE-0 名单闸 | L0 → L1 | BLOCK | 是 |
| GATE-1 事实闸 | L1 → L2 | DEGRADE | 否 |
| GATE-2 口径闸 | L2 内部 | BLOCK | 是 |
| GATE-3 评分闸 | L3 → L4 | DEGRADE | 否 |
| GATE-4 假设闸 | L4 估值 | BLOCK | 是 |
| GATE-5 决策闸 | L5 | BLOCK | 是 |
| GATE-6 代码闸 | 每部分交付 | BLOCK | 是 |

每个闸门统一包含：`contract`、`checks`、`on_failure`、`requires_human`。每次 `run()` 都先生成带唯一 `report_id` 的 JSON 与 Markdown 原始报告，即使全部通过也必须留痕。需要人工确认的闸门此时恒为待确认且不得继续；审核人只能用 `confirm(report_id, ...)` 引用已落盘报告，签字写入独立的追加记录，原报告不被修改，同一报告不允许重复确认。

检查器自身异常使用 `CHECK_ERROR`，与 `DATA_UNAVAILABLE` 严格区分，也不得计入数据覆盖率。

## 行业因子口径

行业模板固定采用实际持仓归纳出的十类口径：半导体与电子硬件、生物科技与制药、有色金属与矿业、新能源制造、电力与公用事业、金融、互联网与软件、数字资产关联、未盈利前沿科技、消费与零售。其中生物科技与制药、消费与零售各保留两档子模板。完整约束见 [`config/factors/README.md`](config/factors/README.md)，不得用通用行业分类替换。

## 不可违反的边界

- 缺失值保留为 `null`，不使用默认值、行业均值或旧值填补。
- 每个数值必须由 [`Value`](src/core/value.py) 携带来源、等级、时点、抓取时间和口径。
- 评分必须能下钻到输入字段及原始来源。
- 删除、覆盖、批量修改先预演，再由人确认。
- 决策与目标价只增不改，并由人署名。
- AI 只读、抽取和整理草稿，不计算、不判断、不交易。
- 所有阈值、权重和口径参数只存在于 `config/`，带版本和生效日期。

## 来源等级

| 等级 | 来源 | 使用规则 |
|---|---|---|
| T1 | 监管指定披露 | 事实层最高优先级 |
| T2 | 公司 IR | 可进入事实层，标注公司口径 |
| T3 | 数据商聚合 | 只作线索，关键字段回溯 T1/T2 |
| T4 | 媒体与社区 | 仅进入待核查，永不参与评分 |

## 仓库结构

```text
config/       版本化参数、来源路由、闸门与行业模板
src/core/     来源等级、Value、失败分类
src/gates/    闸门基类与双格式报告
src/*/        L0-L5 后续模块骨架
web/          React + Vite + PWA 骨架
scripts/      本地脚本与仓库安全检查，不调用 AI
tests/        Part 1 单元测试
docs/         口径、ADR、闸门模板和阶段验收
```

## 本地验证

要求 Python 3.11 或更高版本：

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m pytest
```

启用版本化提交钩子：

```bash
git config core.hooksPath .githooks
chmod +x .githooks/pre-commit scripts/pre_commit_guard.py
```

钩子会扫描暂存区，阻止疑似 API Key、私钥以及 Excel、Parquet、DuckDB、SQLite 等数据文件进入历史。

## 配置

```bash
cp .env.example .env
```

真实凭证只写入本地 `.env`。所有业务数据写入被忽略的 `data/`、`results/` 或 `logs/`，不得提交。

## 当前交付边界

Part 1 只实现架构骨架、来源分级、`Value`、闸门框架、报告器和代码安全闸门。数据抓取、派生指标、评分、估值、AI 研究、API 和前端业务功能均未实现，必须按 Part 2 至 Part 6 的顺序推进并经过外部代码审核。
