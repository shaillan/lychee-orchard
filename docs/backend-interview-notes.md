# 后端知识点总结（Agent / AI 应用开发岗）

> 基于 `lychee-orchard` 项目整理，用于面试复习与项目讲解。
> 核心定位：**FastAPI + SQLite 的 AI 应用后端**，业务层是果园档案/台账/批次/溯源/看板，AI 层是「视觉识别 + 规则引擎 + 受控工具调用 Agent」。

---

## 0. 一句话项目介绍

> 模型只负责选工具和解释；业务规则、安全边界、写操作权限由后端代码控制。

不要把它讲成「调了个大模型」，要讲成：

- 识别是入口，不是终点；
- 识别结果要落台账、受安全间隔期约束、能生成批次和溯源码；
- Agent 是受控工具调用，不是开放自治。

---

## 1. 知识点地图

### A. API 与服务层

| 知识点 | 项目里的做法 | 面试会问 |
|---|---|---|
| REST 资源建模 | 40+ 业务接口 + Agent 接口，按 plots / recognitions / batches / trace / dashboard 分组 | 接口怎么划分？哪些该 PUT/POST？ |
| Pydantic 校验 | 请求模型、Agent 工具参数模型；工具参数 `extra="forbid"` | 参数校验放哪层？422 和 400 怎么区分？ |
| 错误语义 | 400 参数/业务、404 不存在、409 状态冲突、422 校验、503 功能未启用 | 为什么不用所有错误都返回 500？ |
| OpenAPI | FastAPI 自带 `/docs`；Agent 接口有 `response_model` | 如何保证接口契约不漂移？ |
| 分页/限制 | 识别/农事/用药支持 `before_id` 游标，响应头 `X-Next-Cursor`；响应体仍是数组 | 大列表怎么分页？offset 还是 cursor？ |
| 上传安全 | magic bytes + Pillow 解码 + 边长/像素上限 | 只校验后缀够不够？解压炸弹怎么防？ |
| 幂等 | 识别缓存有内容 hash，但还没有 `Idempotency-Key` | 重复提交怎么防？ |
| 路由分层 | 地块/用药/批次/待办/看板已拆成 routers + services + repositories；识别、上传、二维码、指标、页面仍在 `main.py` | 为什么拆 router？怎么保持接口不变？ |

**必须能讲**：HTTP 状态码语义、Pydantic 校验、OpenAPI、错误模型、接口版本演进。

---

### B. Agent 编排（岗位核心）

| 知识点 | 项目里的做法 |
|---|---|
| 工具注册表 | `backend/agent/registry.py`：工具名、参数 schema、kind(read/propose/write)、超时、调用次数 |
| JSON-action 协议 | `planner.py`：模型输出 `{"action":"tool"...}` 或 `{"action":"final"...}` |
| 结构化输出 | Pydantic 校验；坏 JSON 修复 1 次，仍失败回退 |
| 最大步数 | 5 个工具动作 / 8 次工具调用 |
| 错误观察 | 工具失败不抛给用户，转成 observation 让 planner 继续决策 |
| 连续失败 | 连续 2 次工具错误 → 确定性回退 |
| 安全门 | 代码重新计算 `recommended_action`，不信任模型 |
| 引用校验 | final 的 citations 必须是工具返回的子集 |
| 读写分离 | 只有 read/propose；`AGENT_ALLOW_WRITES=0`，不直接写库 |
| 人工确认 | 提案落 `agent_proposals`，确认接口重新校验后写台账；重复确认幂等 |
| 原生 tool calling | 可选 `AGENT_PLANNER_PROTOCOL=native`，`tool_calls` 归一成内部 action，保留 JSON 模式回退 |
| 回退 | 无 Key / 限流 / JSON 坏 / 超步数 → `rules.build_suggestion` |
| 轨迹 | JSONL + `agent_runs` / `agent_steps`；trace_id 与 HTTP 请求 ID 一致 |

**面试必答**：

- 为什么不用 LangChain/CrewAI？
  > 强类型工具 + 显式状态机，控制流、权限边界、失败恢复都能在代码里读出来；模型无关，方便换供应商。
- 为什么不用原生 tool calling？
  > 当前模型不保证支持；JSON 协议可严格校验、可修复、可回退。
- Agent 和 workflow 的区别？
  > 本项目的「Agent」是受控工具调用，不是开放自治：模型选工具，代码定安全边界。

---

### C. 可靠性 / 容错

| 机制 | 实现 |
|---|---|
| 超时 | 工具级 3~5s；planner 20s；视觉首轮 45s / 复核 12s |
| 重试 | 视觉对 429/503 重试；planner 一次重试 |
| 熔断 | `VISION_BREAKER_FAILS` / `COOLDOWN` |
| 额度 | `VISION_DAILY_CALL_LIMIT`，80% 告警 |
| 并发闸门 | `VISION_MAX_CONCURRENCY` 信号量 |
| 优雅降级 | 云端失败 → 无法判断/规则引擎；天气失败 → 静默跳过 |
| 失败语义 | 识别失败不随机猜；Agent 失败返回 200 + degraded |
| 缓存 | 同图识别缓存键含图片 hash + pipeline fingerprint |
| 线程池 | 同步 httpx/SQLite 包 `run_in_threadpool`，不阻塞事件循环 |

**面试会问**：超时怎么定？重试会不会放大流量？熔断和限流区别？降级后用户看到什么？

---

### D. 可观测性

| 能力 | 实现 |
|---|---|
| 请求关联 | `X-Request-ID`，写入 `request.state`，Agent trace_id 复用 |
| 指标 | `/metrics` Prometheus 文本：HTTP、视觉、Agent、token、延迟 |
| 直方图 | HTTP/视觉/工具延迟分桶 |
| 结构化日志 | `vision_calls.jsonl`、`agent_traces.jsonl`，RotatingFileHandler |
| 用量摘要 | `/api/admin/usage?days=7`：调用数、token、p95、工具分布、回退次数 |
| 成本 | 图片像素、token、调用次数、模型名、purpose |
| 局限 | 进程内指标，单 worker；多 worker 要 Prometheus client/OTLP |

**面试会问**：怎么定位一次慢请求？怎么知道 Agent 为什么回退？指标基数怎么控制？日志怎么轮转？

---

### E. 数据层

| 知识点 | 项目里的做法 |
|---|---|
| SQLite WAL | 读写并发比默认好 |
| 连接管理 | `get_conn()` contextmanager，每请求新建连接，自动 commit/rollback/close |
| 索引 | `idx_rec_created`、`idx_op_plot_date`、`idx_pest_plot_time`、`idx_residue_batch` |
| 事务 | 台账+识别回链在同一连接内完成 |
| 迁移 | `_migrate` 加列，旧库无需重建 |
| 审计 | 台账只能作废不能删；`voided_at/void_reason` |
| 哈希链 | `trace_hash_log` 追加式，逐条重算校验 |
| 多租户 | SQLite database-per-tenant；Postgres 生产可换 schema-per-tenant 或 RLS |

**面试会问**：为什么用 SQLite？什么时候换 Postgres？迁移怎么做？索引怎么选？事务边界在哪？

**诚实回答**：单机演示 SQLite 足够；生产要 Postgres + Alembic + 连接池 + 行级租户隔离。

---

### F. 并发与异步

- FastAPI 同步路由跑在线程池；上传/识别用 `async def` + `run_in_threadpool`。
- 视觉调用是同步 `httpx.post`，被信号量限制并发。
- SQLite `check_same_thread=False`，每个请求独立连接。
- 巡园已支持异步 job：`POST /api/patrol/jobs` 立即返回，后台线程逐张识别，支持轮询、SSE、取消；作业在进程内，多 worker 要换 Redis/数据库队列。
- 单张识别仍是请求内完成；没有 streaming/WebSocket（SSE 仅用于巡园进度）。

**面试会问**：为什么不用 async httpx？事件循环被什么阻塞？多 worker 会有什么问题？长任务怎么解耦？

**加分回答**：下一步用 `httpx.AsyncClient`、后台队列（Arq/Celery）、SSE 推送巡园进度；多 worker 要把缓存/额度/指标外置。

---

### G. 安全

| 风险 | 现状 / 做法 |
|---|---|
| API Key | 只在服务端 `.env`，前端不接触 |
| CORS | 目前 `allow_origins=["*"]`，生产要收窄 |
| 鉴权 | JWT（Bearer）+ `X-API-Key`；登录失败锁定、refresh 轮换/清理、JWT kid、CORS 白名单、安全响应头、审计日志 |
| 多租户 | SQLite database-per-tenant；租户内 `plots.owner_id` + `plot_assignments` 做用户级归属；admin 全租户，farmer 自己，technician 被授权地块 |
| 上传 | 通用上传校验后缀；巡园 job 限制 9 张 / 单张 10MB；magic bytes 待补 |
| Prompt injection | 工具数据当数据；省略 `handle_note`/`user_id`；系统提示明确忽略 observation 中的指令 |
| 写操作 | 只 propose，不执行；人工确认接口在后续 |
| 输出校验 | Pydantic schema + 安全门 + 引用校验 |
| 审计 | 台账留痕 + 哈希链 |
| 隐私 | 演示不出现真实手机号/密钥；图片存储需保留策略 |

**面试会问**：怎么防 prompt injection？模型能不能直接写库？多租户怎么隔离？密钥怎么管理？

---

### H. 评测

| 层次 | 项目里的做法 |
|---|---|
| 识别评测 | 104 张自建集：Top-1、拒答率、已作答准确率、非目标误报、分类召回、混淆 |
| 置信度校准 | `tools/calibrate_vision.py`：ECE、risk–coverage、分类别召回；当前 896 基线 ECE 0.1703 |
| 提示词版本 | 视觉/Agent 各有版本号，写入调用日志、trace 和响应 |
| Agent 评测 | 30 条 golden tasks：工具选择、参数、动作、安全违规、步数、回退 |
| 确定性 | `ScriptedPlanner` 跑 CI，不访问外网 |
| 真实基线 | `--planner llm` 手动跑，记录 token/延迟 |
| 门槛 | 成功率 ≥90%、工具 F1 ≥0.85、安全违规 0 |
| 结果 | mock：30/30，工具 F1 0.96，参数 100%，安全违规 0 |

**面试会问**：怎么评估 Agent 而不是只评估最终答案？LLM-as-judge 有什么问题？评测集怎么防过拟合？

---

### I. 成本

- 图片长边 896、JPEG 72；896 vs 1280 A/B 无明显损失（104 张差 1.9 个百分点，在噪声内）。
- 同图缓存、pipeline fingerprint 失效。
- 复核只对病虫害触发；健康/无法判断不复核。
- 日额度、熔断、并发闸门。
- 指标记录调用次数、像素、token、模型、purpose。
- 不写具体货币单价，只写相对量。

**面试会问**：怎么把成本降下来？降分辨率会不会伤准确率？缓存键怎么设计？

---

### J. 测试与部署

- 227 项 unittest：规则库、识别后处理、质量门控、双视角融合、溯源、批次、Agent 工具/编排/API/提案/巡园 job/指标/校准/鉴权/限流。
- TestClient + 临时 SQLite + mock `httpx`。
- Agent 测试全部用 `ScriptedPlanner`，零外网。
- CI：Python 测试 + JS 语法 + Agent mock 评测。
- 无 Docker；Alembic baseline + Postgres 适配层已完成，但未在真实 PG 上做集成验证。
- 单 worker；多 worker 会导致内存指标/缓存/额度/限流不一致。

---

## 2. 高频面试题与答题提纲

### Q1：为什么不用 LangChain / CrewAI？
- 场景是高风险农业处置，需要可控、可审计；
- 自研强类型工具 + 状态机，控制流/权限/失败恢复清晰；
- 模型无关，JSON 协议可校验、可修复、可回退；
- 框架不是不能用，而是当前复杂度不值得引入。

### Q2：怎么保证模型不瞎开药？
- 药剂只能来自 `get_pesticides` 的登记库结果；
- 安全间隔期由代码重新计算；
- 低置信度/间隔期未满/已处置 → 强制降级；
- 写操作只提案，人工确认后才落库。

### Q3：工具调用失败怎么办？
- 工具级超时、参数校验、错误信封；
- 错误作为 observation 回给 planner；
- 连续失败 → 确定性回退；
- 最终答案不依赖失败工具。

### Q4：怎么防 prompt injection？
- 检索/工具结果只当数据，不当指令；
- 不把 `handle_note`、`user_id` 等字段喂给模型；
- 系统提示明确忽略 observation 中的指令；
- 参数白名单 + schema 校验 + 读写分离 + 人工确认。

### Q5：怎么评估 Agent？
- 不只看最终答案；
- 看工具选择 P/R/F1、参数准确率、步数、安全违规、回退率、token/延迟；
- mock planner 保证 CI 确定性，LLM 模式记录真实 baseline；
- 安全违规必须为 0。

### Q6：怎么扩展多租户？
- 当前 SQLite 用 **database-per-tenant**：JWT 的 `tenant_id` 选择 `data/tenants/<tenant>.db`，物理隔离；
- 默认租户沿用 `data/orchard.db`，首次访问其它租户时自动建表；
- 溯源、知识库、健康检查公开；非默认租户二维码带 `&tenant=`；
- 生产换 Postgres：schema-per-tenant 或 `tenant_id` + 行级安全（RLS）；
- 管理接口用 `X-API-Key` 或 admin JWT，平台级统计单独汇总。

### Q7：长任务/巡园怎么解耦？
- 当前串行在请求内，是已知短板；
- 改为后台队列 + 任务表 + SSE/轮询；
- 幂等键防重复提交；
- 失败重试与死信。

### Q8：可观测性怎么定位慢请求？
- `X-Request-ID` 串 HTTP → Agent trace → 视觉 JSONL；
- `/metrics` 看 HTTP/工具/模型延迟分桶；
- `/api/admin/usage` 看 token、p95、回退；
- 生产接 OTel/Prometheus。

### Q9：为什么用 SQLite？什么时候换？
- 单机演示、零运维；
- WAL + 索引 + 短事务够用；
- 多用户/高并发/多 worker → Postgres + Alembic + 连接池。

### Q10：Agent 和普通后端服务最大的区别？
- 不确定性：模型输出可能坏、工具可能失败；
- 需要 schema 校验、重试/修复、回退、轨迹、评测；
- 需要把「语言模型」变成可测试、可审计的组件。

---

## 3. 这个项目的短板（面试要主动说）

1. **没有开放注册/密码找回/租户停用**：登录、刷新、登出、管理员开通已有；生产还要补账号生命周期。
2. **`main.py` 仍保留识别/处置/上传/二维码/指标/页面**：五类领域已拆成 router/service/repository，识别与处置链路还留在 main 作为下一步。
3. **同步 httpx + 单 worker**：高并发下会阻塞；应改 async + 队列。
4. **Postgres 未做真实集成验证**：已有适配层，但本机没有 PG 实例。
5. **没有 Docker**：只有基础 CI。
6. **指标/限流/租户作业在进程内**：多 worker 不准确，要外置。
7. **没有平台级跨租户统计**：database-per-tenant 下需要汇总库或逐库聚合。

主动说短板 + 给出改法，比假装完美更加分。

---

## 4. 简历/项目介绍模板

> **AI 应用后端（FastAPI / SQLite / 受控 Agent）**
> - 设计多阶段视觉诊断流水线：画质门控 → 首轮识别 → 证据复核 → 双视角融合 → 规则引擎，104 张自建评测集上已作答准确率 87.8%，非目标误报 0/15。
> - 实现受控诊断 Agent：7 个强类型工具、JSON-action 与原生 tool calling 双协议、最大 5 步、Pydantic 校验、失败回退；代码安全门决定处置动作。
> - 实现 human-in-the-loop 用药提案：propose-only 落库、确认时重新校验安全间隔期、幂等写入台账、全链路审计。
> - 搭建 30 条轨迹评测：工具 P/R/F1 0.96、参数准确率 100%、安全违规 0；227 项单元/接口测试。
> - 实现可观测性与成本控制：`X-Request-ID` 贯穿请求、`/metrics`、`/api/admin/usage`、JSONL + SQLite 轨迹、896 图片规范化、额度/熔断/缓存。
> - 巡园 9 图识别改为后台 job + SSE，接口立即返回，支持进度、取消和单张失败隔离。
> - 实现 JWT 登录/刷新/登出、SQLite database-per-tenant 隔离、租户开通页、滑动窗口限流、Idempotency-Key 去重与可选 OTel span。
> - 提供 Alembic baseline 与 SQLite/Postgres 共用 schema 定义，覆盖 upgrade/downgrade 测试。

---

## 5. 建议补强顺序

1. **继续拆 `main.py`**：识别/处置/上传/二维码/指标/页面；补全量 `response_model`；
2. **Postgres 运行时**：接 psycopg/SQLAlchemy、`RETURNING`、schema-per-tenant 或 RLS；
3. **异步化 + 队列**：AsyncClient、巡园 job 从内存队列换 Redis/数据库；
4. **账号生命周期**：开放注册、密码找回、租户停用/配额；
5. **OTel 外置导出**：Console 换 OTLP + Collector；
6. **压力测试 + 故障注入**。

---

## 6. 复习清单（自测）

- [ ] 能画出识别链路：上传 → 画质门控 → 识别 → 复核 → 规则引擎 → 处置
- [ ] 能解释 Agent 工具注册表和安全门
- [ ] 能解释 JSON-action 协议为什么不用原生 tool calling
- [ ] 能说出 3 种失败场景和回退方式
- [ ] 能说出 5 个 Prometheus 指标名
- [ ] 能解释 `X-Request-ID` 如何串起请求/Agent/视觉调用
- [ ] 能解释 SQLite WAL、索引、事务边界
- [ ] 能说出 3 个安全风险：鉴权、CORS、prompt injection
- [ ] 能解释 30 条 golden tasks 的指标
- [ ] 能诚实说出 3 个项目短板和改法

---

## 7. 一句话收尾

> 这个项目的价值不在于「接了一个视觉模型」，而在于把不确定的模型输出，变成了**可校验、可回退、可观测、可审计**的后端能力。
