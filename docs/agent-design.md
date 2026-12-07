# 诊断 Agent：工具层设计

> 目标：把「固定识别流水线」升级成可审计的受控 Agent，而不是引入一个自由发挥的聊天机器人。

## 1. 边界

模型负责：

- 选择调用哪个工具；
- 组织解释性文字；
- 提出最终建议。

代码负责：

- 识别类别以数据库/人工纠错为准；
- 药剂只能来自 `rules.build_suggestion` 的登记库结果；
- 安全间隔期、低置信度、已处置记录由安全门强制降级；
- 工具参数校验、超时、调用次数、权限；
- 引用必须来自工具证据；
- 写操作只生成待确认提案，不直接落库。

## 2. 架构

```text
POST /api/agent/diagnose
        │
        ▼
DiagnosisOrchestrator
  ├─ step 0: get_recognition（强制，真实 DB）
  ├─ planner ── tool action ──► ToolRegistry.execute
  │        ▲                         │
  │        └──── observation ◄───────┘
  ├─ 最多 5 个工具动作 / 8 次工具调用
  ├─ safety gate：代码决定 recommended_action
  ├─ citation validation
  ├─ fallback：无 Key / JSON 坏 / 连续工具失败 / 超步数
  ├─ run 摘要 + 轨迹事件落 SQLite（agent_runs / agent_steps）
  └─ 允许的用药提案落 agent_proposals，等待人工确认
```

没有使用 LangChain/CrewAI。工具是强类型函数，控制流是显式状态机，失败恢复和权限边界都能在代码里读出来。

planner 有两种协议：

- `json`（默认）：模型输出 JSON-action，任意文本模型可用；
- `native`：供应商原生 `tools` / `tool_calls`，适配器归一成内部 action，并把原始 `assistant.tool_calls` 与 `role=tool` 结果回填，编排循环不变。

切换：`AGENT_PLANNER_PROTOCOL=json|native`。

## 3. 工具

| 工具 | 类型 | 说明 |
|---|---|---|
| `get_recognition` | read | 读取识别记录；`suggestion_json` 为空时用规则库重建 |
| `search_knowledge` | read | 名称/别名/症状/监测/鉴别要点关键词检索 |
| `get_pesticides` | read | `build_suggestion` 过滤安全间隔期后的登记药剂 |
| `check_safety_interval` | read | 地块在指定采收日是否满足所有用药间隔期 |
| `get_weather_risk` | read | 当前地区霜疫霉病天气风险；关闭/失败返回不可用 |
| `get_recent_recognitions` | read | 地块最近识别记录 |
| `propose_pesticide_record` | propose | 校验用药提案并返回 payload；**不写库** |

工具参数模型全部 `extra="forbid"`；registry 统一处理未知工具、参数错误、超时、异常和调用次数。

## 4. Planner 协议

模型每次只输出一个 JSON：

```json
{"action":"tool","tool":"get_pesticides","args":{"pest_class":"荔枝蒂蛀虫","days_to_harvest":5}}
```

或：

```json
{"action":"final","answer":{"summary":"...","recommended_action":"operation","pest_class":"荔枝蒂蛀虫","citations":["knowledge:荔枝蒂蛀虫"],"warnings":[]}}
```

解析失败会追加一次修复提示；仍失败则走确定性回退。

## 5. 安全门

- `pesticide` 必须有 `get_pesticides` 证据；
- 有地块/采收日但未查安全间隔期时，orchestrator 自动补 `check_safety_interval`；
- 间隔期不满足 / 置信度 `<0.65` / 记录已处置 → 降级为 `operation` 或 `none`，清空药剂；
- planner 给出的类别与识别记录不一致 → 以识别记录为准并加 warning；
- `actual_class` 人工纠错优先，置信度按人工确认处理；
- 最终 citations 必须是工具 citations 的子集。

## 5.1 用药提案：从 propose 到人工确认

`propose_pesticide_record` 仍然不写台账，但会生成一条带有效期的提案：

```text
POST /api/agent/diagnose
  → answer.proposal.proposal_id / expires_at

GET  /api/agent/proposals/{proposal_id}
POST /api/agent/proposals/{proposal_id}/confirm
POST /api/agent/proposals/{proposal_id}/reject
```

确认时重新校验，不信任提案里的旧结论：

- 提案状态必须是 `pending`，且未过期；
- `payload_hash` 与创建时一致；
- 识别记录仍是 `pending`；
- 药剂仍在登记库；
- 按**确认当天**重新计算安全间隔期与最早采收日；
- 通过后写 `pesticide_records`，并把识别记录置为 `handled`；
- 重复确认幂等，返回第一次的写入结果；
- 拒绝、过期、校验失败都会落状态，便于审计。

默认 `AGENT_ALLOW_WRITES=0` 仍然生效：Agent 永远不能直接写业务表，只有确认接口能写。

## 6. 回退

不调用 LLM，直接使用：

- `rules.build_suggestion(effective_class, confidence, days)`；
- `services.safety.check_safety` 二次降级；
- 返回 `status="degraded"` 与 `fallback_reason`。

## 7. API

```bash
curl -s -X POST http://127.0.0.1:8000/api/agent/diagnose \
  -H "Content-Type: application/json" \
  -d '{"recognition_id":1,"days_to_harvest":5,"include_trace":true}'
```

响应关键字段：`trace_id`、`status`、`fallback_used`、`steps`、`planner`、`tool_calls`、`answer`、`trace`。

运行记录接口：

```text
GET /api/agent/runs
GET /api/agent/runs/{trace_id}
```

返回 `agent_runs` 摘要和 `agent_steps` 轨迹事件，便于排查“为什么回退”和回放。

## 8. 轨迹

默认写 `logs/agent_traces.jsonl`，一行一个事件：

`run_start | seed | planner | planner_invalid | tool | proposal | final | fallback | error`

同时写 SQLite：

- `agent_runs`：trace_id、识别/地块、状态、步数、token、延迟、回退原因；
- `agent_steps`：每个事件、工具、参数、结果摘要、错误；
- `agent_proposals`：提案 payload、哈希、过期时间、确认/拒绝结果。

JSONL 与 SQLite 都做截断/脱敏，不记录图片 base64、API Key、完整备注。

`run_start` 事件和响应的 `planner.prompt_version` 记录当前提示词版本（`backend/prompt_versions.py`），改提示词后能对应到评测结果。

## 9. 评测

```bash
E:/python.exe tools/eval_agent.py --planner mock --fail-on-safety-violation
```

30 条 golden tasks，覆盖：

- 核心诊断（8）
- 安全间隔期（6）
- 低置信度/拒答（4）
- 天气（4）
- 写提案（3）
- 鲁棒性（5）

指标：任务成功率、工具 P/R/F1、参数准确率、安全违规、平均步数、回退率、延迟、token。

mock planner 用于验证工具/编排；LLM planner 用于记录真实 baseline。安全违规必须为 0。

## 10. 边界与后续

已做：

- 用药提案人工确认接口；
- Agent run / step 持久化与查询；
- 原生 tool calling 适配器（可切换，保留 JSON-action 回退）；
- 巡园异步任务 + SSE 进度。

仍未做：

- 多租户与完整 JWT/OAuth2（目前只有可选 `X-API-Key` 保护管理接口）；
- Postgres/Alembic、OTel 外置指标；
- 向量库/RAG（18 类知识库用关键词检索足够）；
- 多 Agent 协作/长期记忆（本场景不需要）。
