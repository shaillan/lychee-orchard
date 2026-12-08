# 可观测性设计

## 目标

- 能回答：请求慢在哪、失败在哪、调用花了多少 token、Agent 为什么回退；
- 不引入 Prometheus/OTel 依赖，单机演示可直接用；
- 页面只显示人类可读结论，技术数据留在后端。

## 1. 请求关联

中间件为每个请求生成 `X-Request-ID`：

- 写入 `request.state.request_id`；
- 返回响应头 `X-Request-ID`；
- Agent 路由把它作为 `trace_id`，所以 `logs/agent_traces.jsonl` 的 trace_id 就是 HTTP 请求 ID；
- 视觉调用的 JSONL 本来就有 `request_id`，可继续下钻到每次模型调用。

```bash
curl -i http://127.0.0.1:8000/api/plots
# X-Request-ID: 3f2b...
```

## 2. `/metrics`

Prometheus 文本格式，无需额外依赖：

- `orchard_http_requests_total{method,path,status}`
- `orchard_http_request_duration_seconds`（histogram）
- `orchard_vision_calls_total{purpose,status,model}`
- `orchard_vision_latency_seconds`（histogram）
- `orchard_vision_total_tokens_total` / `orchard_vision_prompt_tokens_total` / `orchard_vision_completion_tokens_total`
- `orchard_vision_image_pixels_total`
- `orchard_agent_run_started_total`
- `orchard_agent_runs_total{status,reason}`
- `orchard_agent_tool_calls_total{tool,ok}`
- `orchard_agent_tool_latency_seconds`（histogram）
- `orchard_agent_planner_calls_total{model}`
- `orchard_agent_total_tokens_total`

```bash
curl -s http://127.0.0.1:8000/metrics
```

`/metrics` 本身、`/assets`、`/static` 不计入 HTTP 指标，避免噪音。

指标按事件出现：进程启动后没有真实视觉调用或 Agent 运行时，对应的
`orchard_vision_*` / `orchard_agent_*` series 不会出现，不是未生效。
先触发一次识别或 `POST /api/agent/diagnose`，再看 `/metrics`。

## 3. `/api/admin/usage`

读取 `logs/vision_calls.jsonl` 与 `logs/agent_traces.jsonl`，按天汇总：

```json
{
  "days": 7,
  "vision": {
    "calls": 0,
    "errors": 0,
    "by_purpose": {},
    "tokens": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
    "avg_latency_ms": 0,
    "p95_latency_ms": 0,
    "image_pixels": 0
  },
  "agent": {
    "runs": 0,
    "finals": 0,
    "fallbacks": 0,
    "tools": 0,
    "by_tool": {},
    "planner_tokens": 0
  }
}
```

```bash
curl -s 'http://127.0.0.1:8000/api/admin/usage?days=7'
```

默认无鉴权，适合本机/内网演示。设置 `AUTH_ENABLED=1` + `ADMIN_API_KEY=...` 后，
`/metrics`、`/api/admin/usage` 和 Agent 提案确认/拒绝接口需要 `X-API-Key`：

```bash
curl -s -H "X-API-Key: $ADMIN_API_KEY" http://127.0.0.1:8000/api/admin/usage
```

## 4. JSONL 日志

| 文件 | 内容 | 关键字段 |
|---|---|---|
| `logs/vision_calls.jsonl` | 每次视觉调用 | request_id、purpose、model、prompt_version、pipeline_version、latency_ms、tokens、image_pixels |
| `logs/agent_traces.jsonl` | 每次 Agent 运行 | trace_id、event、step、tool、prompt_version、latency_ms、tokens、error |

两者都通过 `RotatingFileHandler` 轮转（10MB × 5），不记录图片 base64 或 API Key。

## 5. 已知边界

- 指标是进程内内存，单 worker 准确；多 worker 会各自统计，需换 Prometheus client/OTLP；
- `/api/admin/usage` 每次请求实时读 JSONL，日志很大时应改成定时预聚合；
- 目前没有告警规则和 Dashboard，只提供指标与摘要；
- HTTP path 使用路由模板归一化，避免每个 ID 生成一条时间序列。

## 6. 健康检查与错误关联

- `GET /healthz`：进程存活，不查 DB；
- `GET /readyz`：执行 `SELECT 1`，DB 不可用返回 503；
- 错误响应统一为 `{code, message, detail, request_id}`，旧前端继续读 `detail`；
- 错误响应同样经过中间件，带 `X-Request-ID`，可与 Agent / 视觉 JSONL 对齐。

## 7. OpenTelemetry（可选）

默认关闭；设置 `OTEL_ENABLED=1` 后：

- `http.request`：方法、路由、租户、状态码；
- `vision.call`：模型、purpose、HTTP 状态；
- `agent.tool`：工具名、kind、是否成功、错误码、延迟。

当前用 `ConsoleSpanExporter` 输出到控制台，方便本地验证；生产换成 OTLP exporter 并接 Collector。未安装 OTel 包或关闭时全部是 no-op，不影响主流程。

```bash
OTEL_ENABLED=1 OTEL_EXPORTER=console E:/python.exe run.py
```

## 8. 安全响应头与审计

- `X-Content-Type-Options: nosniff`
- `X-Frame-Options: SAMEORIGIN`
- `Referrer-Policy: no-referrer`
- `Permissions-Policy` 默认关闭定位/麦克风，允许同源摄像头
- HTTPS 下追加 HSTS
- 登录、提案确认/拒绝、租户开通、地块分配/转移写 `audit_log`，管理员通过 `GET /api/admin/audit` 查看。

## 9. 置信度校准

可观测性不只看“准不准”，还要看“模型有多确信”：

```bash
E:/python.exe tools/calibrate_vision.py \
  --input data/eval/ab-896.json \
  --out data/eval/calibration-896.md \
  --json data/eval/calibration-896.json
```

输出：

- ECE：置信度与真实正确率的差距；
- risk–coverage：只保留高置信度样本时，准确率如何变化；
- 分类别召回：定位长尾类别。

当前 896 基线：104 张，总体 62.5%，已作答 67.6%，ECE 0.1703。
