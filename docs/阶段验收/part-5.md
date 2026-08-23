# Part 5A 阶段验收报告

> 基线：`part-4a-complete`（`c203cdf`）
> 范围：只读展示层、认证、响应式 PWA 与 Cloudflare Tunnel 配置
> 明确排除：所有写操作、研究编辑、决策留痕与 Part 5B

## 1. 交付结论

Part 5A 已实现受认证保护的只读投研界面。FastAPI 仅暴露任务书规定的
六个 GET 端点；React/Vite 客户端展示观察池、因子下钻、组合联动和预期差，
不在浏览器重算评分，也不打包任何真实名单、持仓或研究数据。

任务书已原样归档至：
`docs/任务书/开发任务书-第五部分-前端与移动端.md`。

## 2. 交付物对应

| 交付物 | 实现 |
|---|---|
| P5-1 | `src/api/`：只读 FastAPI、Basic/Cloudflare Access 认证、Value 契约检查 |
| P5-2 | `web/`：React 18 + Vite 6，运行时读取认证 API |
| P5-3 | 分市场观察池、数据体检条、关注人/模板/代码筛选 |
| P5-4 | 行内展开与独立研究页；总分→类别→因子→公式输入→Value 元数据 |
| P5-5 | 持仓风险置顶、高分未持仓、统一币种换算与缺失阻断 |
| P5-6 | 财报日历、完整/降级四象限容器、AI 草稿标记 |
| P5-7 | HTTP Basic 回退、Cloudflare Access 白名单与 Tunnel 示例 |
| P5-8 | PWA manifest、Service Worker、主屏图标与移动底部导航 |
| P5-9 | 本报告 |

## 3. API 与数据契约

- 端点：`/api/universe`、`/api/symbol/{code}`、`/api/portfolio`、
  `/api/earnings/calendar`、`/api/earnings/quadrant`、`/api/health`。
- OpenAPI 方法集合实测仅为 `GET`；POST/PUT/PATCH/DELETE 均返回 405。
- 未认证与错误密码访问均返回 401；正确认证返回 200。
- 数值通过 `Value` 结构返回，至少含 value/source/tier/as_of/fetched/method。
- null 保留 null，并提供 reason 与“待补”显示值，不以 0 替代。
- 实际快照完整保留 200 只：US 67、HK 58、CN 72、INDEX 1、FUTURE 1、
  CRYPTO 1；未知市场不会因固定标签被静默遗漏。

### 实际数据体检

| 项目 | 可用 / 总数 | 口径 |
|---|---:|---|
| 现价 | 140 / 200 | 本机已落盘最新行情快照 |
| 评分明细账 | 194 / 200 | Part 3 v6 stage 1 明细账 |
| 三表 | 119 / 200 | revenue/net_income/equity 三项均可用 |
| 自建估值 | 51 / 200 | Part 3 r2 自建估值表 |

## 4. 验收结果

| 编号 | 结果 | 证据 |
|---|---|---|
| H1 | PASS | 所有数据端点未认证 401 |
| H2 | PASS | 递归契约测试拒绝 Value 外裸 float |
| H3 | PASS | 实际抽样 PFE、AVNT、SMCI、CNQ、NVDA 四层结构可达 |
| H4 | PASS | null 带原因；页面统一显示“待补” |
| H5 | PASS | P1 为每个市场组第一排序键；fixture 回归测试锁定 |
| H6 | PASS | 服务端按市场分组独立排序，前端一次仅激活一个市场 |
| H7 | PASS | A股区域固定“降级版”，回归测试禁止超预期/不及预期字样 |
| H8 | PASS | ai_draft 内容使用独立底色与“AI 草稿·未确认”标记 |
| H9 | PASS（数据降级） | 1000 HKD × 0.128 = 128 USD；汇率来源与日期随 Value 返回 |
| H10 | PARTIAL | manifest/mobile CSS/主屏模式测试通过；沙箱内无法生成运行截图 |
| H11 | PASS（见声明） | 本机与隔离 Python 环境均 150 passed, 1 skipped；前端生产构建通过 |

## 5. 测试与构建

### 本机

- Python：`150 passed, 1 skipped in 2.83s`。
- 新增 Part 5 测试：`7 passed`。
- 前端：Vite production build 成功，1578 modules transformed。
- 产物：JS 166.57 kB，CSS 12.13 kB（均为未压缩体积）。
- `git diff --check` 通过。

### 隔离环境

- 新建独立 Python 虚拟环境并使用本机已验收依赖集。
- 结果：`150 passed, 1 skipped in 3.55s`。
- 唯一跳过项为既有私人名单 live 测试。

## 6. 安全边界

1. 前端源代码和构建产物不含标的、持仓或研究数据。
2. API 和静态界面由同一认证中间件保护。
3. 认证未配置时默认拒绝访问，不存在无密码回退。
4. Cloudflare token、密码哈希、邮箱白名单仅允许进入本机 `.env`。
5. Service Worker 明确不缓存 `/api/` 响应。
6. SQLite 通过 `mode=ro` 打开，5A 不持久化任何变更。

## 7. 主动声明

1. **实际汇率缺口**：当前事实仓没有可审计的 HKD/USD 序列。因此真实组合的
   港股统一币种市值与组合总市值显示“待补”，没有采用在线临时报价、默认汇率
   或上一日数值。换算代码与带日期 fixture 已通过 H9。
2. **四象限持久化缺口**：Part 4A 已有计算规则，但本机尚无已落盘的四象限结果
   快照。5A 返回空集合与明确原因，没有在 API 或浏览器重算。
3. **历史 beat 缺口**：财报日历可读，过去八次 beat 序列尚未持久化，因此以
   null + reason 展示。
4. **公式输入的可用性**：四层数据结构完整；某些 L3 明细账只保存派生结果，
   对应底层事实字段尚未落仓时，第 3/4 层保留字段名并返回 null + reason。
5. **本地会话取舍**：任务书同时要求“无任何 POST”与用户名密码登录。本轮本机
   采用逐请求 HTTP Basic，不创建应用会话；公网 8 小时会话与过期由 Cloudflare
   Access 执行。
6. **视觉实测限制**：当前执行沙箱拒绝本地端口监听，系统 Chrome 在沙箱内以
   SIGABRT 退出，因此未能产出桌面/手机运行截图。已完成生产构建、移动断点与
   PWA 静态验收，但 H10 运行截图仍需在非沙箱环境复核。
7. **前端干净安装限制**：当前网络 DNS 不可用，无法从 npm registry 重新下载
   浏览器与包。已提交锁文件并使用仓库现有依赖缓存完成 production build；
   Python 侧已在隔离环境完成全量测试。
8. **模型路由**：当前 Codex 任务无法在单一任务内切换到用户指定的 Terra/Sol
   子模型；前端与 Tunnel 配置均由当前执行模型完成，未伪称模型切换。
9. **严格停在 5A**：未实现编辑、导入、确认、删除、决策记录、评分权重调整、
   扫描触发或任何其他写操作。

## 8. 结论

Part 5A 的只读业务边界、认证、数据契约、三层信息架构和 PWA 外壳已完成；
H10 的实际多视口截图是唯一待外部环境复核项。代码在本标签后停止，不进入 5B。
