"""集中配置：读取项目根目录 .env 与环境变量。

不要把真实 Key 提交到仓库；复制 .env.example 为 .env 后填写。
"""
from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_dotenv(path: Path) -> None:
    """极简 .env 解析：KEY=VALUE，忽略注释与空行，不覆盖已有环境变量。"""
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key:
            os.environ.setdefault(key, value)


_load_dotenv(BASE_DIR / ".env")


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, str(default)).strip())
    except ValueError:
        return default

# ---------------------------------------------------------------------------
# 病虫害识别
# ---------------------------------------------------------------------------
# auto：有云端 Key 走云端视觉 API，其次自定义 VISION_API_URL，最后本地模拟
# api / dashscope：OpenAI 兼容的云端视觉接口（智谱 GLM / 通义千问 / 豆包 / 硅基流动…）
# custom / mock：强制指定
VISION_PROVIDER = os.environ.get("VISION_PROVIDER", "auto").strip().lower()

# 兼容旧变量名：DASHSCOPE_* 仍可用，新配置建议写 VISION_*
DASHSCOPE_API_KEY = os.environ.get("DASHSCOPE_API_KEY", "").strip()
DASHSCOPE_BASE_URL = os.environ.get("DASHSCOPE_BASE_URL", "").strip()

_ZHIPU_URL = "https://open.bigmodel.cn/api/paas/v4/chat/completions"
_DASHSCOPE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"

VISION_API_KEY = os.environ.get("VISION_API_KEY", "").strip() or DASHSCOPE_API_KEY

# 端点优先级：VISION_BASE_URL > 旧 DASHSCOPE_BASE_URL > 按旧 Key 推断 > 智谱（默认免费）
if os.environ.get("VISION_BASE_URL", "").strip():
    VISION_BASE_URL = os.environ["VISION_BASE_URL"].strip()
elif DASHSCOPE_BASE_URL:
    VISION_BASE_URL = DASHSCOPE_BASE_URL
elif DASHSCOPE_API_KEY:
    VISION_BASE_URL = _DASHSCOPE_URL
else:
    VISION_BASE_URL = _ZHIPU_URL

# 模型名留空时按端点自动选：智谱 → glm-4.1v-thinking-flash（免费），其余 → qwen-vl-plus
_DEFAULT_MODEL = "glm-4.1v-thinking-flash" if "bigmodel" in VISION_BASE_URL else "qwen-vl-plus"
VISION_MODEL = os.environ.get("VISION_MODEL", "").strip() or _DEFAULT_MODEL

# 备选模型：主模型限流/不可用时自动切换（免费档 1305 很常见），留空则不切换
VISION_FALLBACK_MODEL = os.environ.get("VISION_FALLBACK_MODEL", "").strip()

# 图片传参格式：data_uri（默认，带 data:image/jpeg;base64, 前缀）| raw（纯 base64，个别网关要求）
VISION_IMAGE_FORMAT = os.environ.get("VISION_IMAGE_FORMAT", "data_uri").strip().lower()
VISION_TIMEOUT = _env_float("VISION_TIMEOUT", 45.0)

# 二次确认：首轮识别为病虫害后，再用同一模型复核图中是否真有该症状。
# 未通过严格降级为「无法判断」；复核调用失败则保留首轮结果（fail-open）。
VISION_CONFIRM = os.environ.get("VISION_CONFIRM", "1").strip().lower() not in (
    "0", "false", "no", "off",
)
VISION_CONFIRM_TIMEOUT = _env_float("VISION_CONFIRM_TIMEOUT", 12.0)


def _env_int(name: str, default: int) -> int:
    try:
        return int(float(os.environ.get(name, str(default)).strip()))
    except ValueError:
        return default

# 送云端前把图片规范化：长边上限（0 = 原样发送）与 JPEG 质量。
# 客户端已把拍照压到长边 1080，这里再收到 896，单张像素约降 31%；
# 首轮 / 重问 / 复核共用同一份字节，落盘保存的仍是原图。
# 若小目标（蓟马、瘿螨）识别回归，先调到 960 / 1024 或设 0 关闭。
VISION_MAX_SIDE = max(0, _env_int("VISION_MAX_SIDE", 896))
VISION_JPEG_QUALITY = min(95, max(40, _env_int("VISION_JPEG_QUALITY", 72)))

# 拍摄质量门控：明显失焦/过暗/过小的照片先提示重拍，不发起云端识别。
# 前端可传 force=true 跳过；关闭后所有照片都会照常送模型。
PHOTO_QUALITY_ENABLED = os.environ.get("PHOTO_QUALITY_ENABLED", "1").strip().lower() not in (
    "0", "false", "no", "off",
)

# 成本控制：并发上限、每日调用额度、熔断。0 表示不限/关闭。
# 免费档限流频繁，突发流量全部打到上游只会换来更多 429 和重试，
# 所以这里用信号量把并发压在能稳定拿到结果的范围内。
VISION_MAX_CONCURRENCY = max(1, _env_int("VISION_MAX_CONCURRENCY", 3))
VISION_DAILY_CALL_LIMIT = max(0, _env_int("VISION_DAILY_CALL_LIMIT", 0))
VISION_BREAKER_FAILS = max(0, _env_int("VISION_BREAKER_FAILS", 5))
VISION_BREAKER_COOLDOWN = _env_float("VISION_BREAKER_COOLDOWN", 120.0)

# 每次视觉调用的成本埋点（JSONL），用于统计调用次数 / 图片像素 / token。
VISION_METRICS = os.environ.get("VISION_METRICS", "1").strip().lower() not in (
    "0", "false", "no", "off",
)
VISION_METRICS_LOG = (
    os.environ.get("VISION_METRICS_LOG", "").strip()
    or str(BASE_DIR / "logs" / "vision_calls.jsonl")
)

# ---------------------------------------------------------------------------
# 诊断 Agent：工具层 / 受控编排 / 轨迹
# ---------------------------------------------------------------------------
AGENT_ENABLED = os.environ.get("AGENT_ENABLED", "1").strip().lower() not in (
    "0", "false", "no", "off",
)
AGENT_PLANNER = os.environ.get("AGENT_PLANNER", "auto").strip().lower()
AGENT_API_KEY = os.environ.get("AGENT_API_KEY", "").strip() or VISION_API_KEY
AGENT_BASE_URL = os.environ.get("AGENT_BASE_URL", "").strip() or VISION_BASE_URL
AGENT_MODEL = os.environ.get("AGENT_MODEL", "").strip() or VISION_MODEL
AGENT_TIMEOUT = _env_float("AGENT_TIMEOUT", 20.0)
AGENT_MAX_STEPS = max(1, _env_int("AGENT_MAX_STEPS", 5))
AGENT_MAX_TOOL_CALLS = max(1, _env_int("AGENT_MAX_TOOL_CALLS", 8))
AGENT_MAX_CONSECUTIVE_ERRORS = max(1, _env_int("AGENT_MAX_CONSECUTIVE_ERRORS", 2))
AGENT_MAX_TOKENS = max(0, _env_int("AGENT_MAX_TOKENS", 1024))
AGENT_TEMPERATURE = _env_float("AGENT_TEMPERATURE", 0.1)
AGENT_REPAIR_ATTEMPTS = max(0, _env_int("AGENT_REPAIR_ATTEMPTS", 1))
AGENT_MAX_RESULT_CHARS = max(500, _env_int("AGENT_MAX_RESULT_CHARS", 4000))
AGENT_MAX_CONTEXT_CHARS = max(4000, _env_int("AGENT_MAX_CONTEXT_CHARS", 24000))
AGENT_TRACE = os.environ.get("AGENT_TRACE", "1").strip().lower() not in (
    "0", "false", "no", "off",
)
AGENT_TRACE_LOG = (
    os.environ.get("AGENT_TRACE_LOG", "").strip()
    or str(BASE_DIR / "logs" / "agent_traces.jsonl")
)
AGENT_ALLOW_WRITES = os.environ.get("AGENT_ALLOW_WRITES", "0").strip().lower() not in (
    "0", "false", "no", "off",
)
AGENT_TOOL_TIMEOUT = _env_float("AGENT_TOOL_TIMEOUT", 5.0)

# Planner 协议：json = 手写 JSON-action（默认，兼容任意文本模型）；
# native = 走供应商原生 tools/tool_calls；auto = 当前按 json 处理。
AGENT_PLANNER_PROTOCOL = os.environ.get("AGENT_PLANNER_PROTOCOL", "json").strip().lower()
if AGENT_PLANNER_PROTOCOL not in ("json", "native", "auto"):
    AGENT_PLANNER_PROTOCOL = "json"

# 提案有效期：过期后不能再确认，必须重新诊断生成新提案。
AGENT_PROPOSAL_TTL_MINUTES = max(1, _env_int("AGENT_PROPOSAL_TTL_MINUTES", 60))

# Agent 运行记录是否落 SQLite（轨迹仍写 JSONL）。关闭后只保留日志。
AGENT_PERSIST_RUNS = os.environ.get("AGENT_PERSIST_RUNS", "1").strip().lower() not in (
    "0", "false", "no", "off",
)

# ---------------------------------------------------------------------------
# 最小鉴权：默认关闭，保持比赛/本地演示零配置。
# 打开后，管理接口（/metrics、/api/admin/*）和 Agent 提案确认需要 X-API-Key。
# 生产环境应换成 JWT/OAuth2，并补 tenant_id 行级隔离。
# ---------------------------------------------------------------------------
AUTH_ENABLED = os.environ.get("AUTH_ENABLED", "0").strip().lower() not in (
    "0", "false", "no", "off",
)
ADMIN_API_KEY = os.environ.get("ADMIN_API_KEY", "").strip()
JWT_SECRET = os.environ.get("JWT_SECRET", "").strip()
JWT_ALGORITHM = os.environ.get("JWT_ALGORITHM", "HS256").strip() or "HS256"
JWT_ISSUER = os.environ.get("JWT_ISSUER", "lychee-orchard").strip()
JWT_EXPIRE_MINUTES = max(5, _env_int("JWT_EXPIRE_MINUTES", 720))
REFRESH_TOKEN_DAYS = max(1, _env_int("REFRESH_TOKEN_DAYS", 30))
REFRESH_CLEANUP_DAYS = max(1, _env_int("REFRESH_CLEANUP_DAYS", 7))
LOGIN_MAX_FAILURES = max(1, _env_int("LOGIN_MAX_FAILURES", 5))
LOGIN_LOCK_MINUTES = max(1, _env_int("LOGIN_LOCK_MINUTES", 15))
PASSWORD_MIN_LENGTH = max(6, _env_int("PASSWORD_MIN_LENGTH", 8))
DATA_RETENTION_DAYS = max(7, _env_int("DATA_RETENTION_DAYS", 90))
AGENT_RUN_RETENTION_DAYS = max(3, _env_int("AGENT_RUN_RETENTION_DAYS", 30))
IDEMPOTENCY_TTL_DAYS = max(1, _env_int("IDEMPOTENCY_TTL_DAYS", 7))
CLEANUP_ON_STARTUP = os.environ.get("CLEANUP_ON_STARTUP", "1").strip().lower() not in (
    "0", "false", "no", "off",
)
JWT_KEY_ID = os.environ.get("JWT_KEY_ID", "v1").strip() or "v1"

# CORS：默认只允许本机 H5/看板；局域网或独立前端请改成自己的域名列表。
_cors = os.environ.get(
    "CORS_ORIGINS",
    "http://127.0.0.1:8000,http://localhost:8000",
).strip()
CORS_ORIGINS = [x.strip() for x in _cors.split(",") if x.strip()] or ["http://127.0.0.1:8000"]

# 上传安全：单张图片大小、边长、总像素上限；超出直接 400，不进入识别链路。
MAX_UPLOAD_MB = max(1, _env_int("MAX_UPLOAD_MB", 10))
MAX_IMAGE_SIDE = max(1000, _env_int("MAX_IMAGE_SIDE", 12000))
MAX_IMAGE_PIXELS = max(1_000_000, _env_int("MAX_IMAGE_PIXELS", 40_000_000))

# 进程内限流：按「租户 + IP + 路径」滑动窗口计数，保护贵的接口。
RATE_LIMIT_ENABLED = os.environ.get("RATE_LIMIT_ENABLED", "1").strip().lower() not in (
    "0", "false", "no", "off",
)
RATE_LIMIT_PER_MINUTE = max(1, _env_int("RATE_LIMIT_PER_MINUTE", 60))

# OpenTelemetry：默认关闭；打开后 HTTP / 视觉 / Agent 工具会生成 span。
OTEL_ENABLED = os.environ.get("OTEL_ENABLED", "0").strip().lower() not in (
    "0", "false", "no", "off",
)
OTEL_SERVICE_NAME = os.environ.get("OTEL_SERVICE_NAME", "lychee-orchard").strip()
OTEL_EXPORTER = os.environ.get("OTEL_EXPORTER", "console").strip().lower()

# 自定义视觉 API（约定：POST {image_base64, plot_id} -> {class, confidence, bbox}）
# 变量名与云端 VISION_API_KEY 分开，否则 auto 模式会把自定义接口误判成云端
VISION_CUSTOM_URL = os.environ.get("VISION_CUSTOM_URL", "").strip()
VISION_CUSTOM_KEY = os.environ.get("VISION_CUSTOM_KEY", "").strip()

# ---------------------------------------------------------------------------
# 一物一码
# ---------------------------------------------------------------------------
# 设置后二维码内容为 {QR_BASE_URL}/trace?code=xxx，便于消费者用微信/H5 扫码查看；
# 留空则二维码内容就是溯源码本身，由小程序「扫一扫」解析。
QR_BASE_URL = os.environ.get("QR_BASE_URL", "").strip()


# ---------------------------------------------------------------------------
# 天气联动（Open-Meteo，免 Key）
# ---------------------------------------------------------------------------
# 0 / false / no / off 关闭；关闭后待办里不会出现天气预警，也不发外网请求。
WEATHER_ENABLED = os.environ.get("WEATHER_ENABLED", "1").strip().lower() not in (
    "0", "false", "no", "off",
)
WEATHER_LAT = _env_float("WEATHER_LAT", 23.55)
WEATHER_LON = _env_float("WEATHER_LON", 113.58)
WEATHER_LOCATION = os.environ.get("WEATHER_LOCATION", "广东省广州市从化区").strip()
WEATHER_TIMEOUT = _env_float("WEATHER_TIMEOUT", 3.0)
