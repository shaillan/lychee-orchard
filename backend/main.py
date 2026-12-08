"""FastAPI 应用：果园电子档案 + 病虫害识别 + 品质溯源 + 数据看板。"""
from __future__ import annotations

import hashlib
import io
import json
import logging
import re
import time
from collections import Counter
from datetime import date, datetime
from pathlib import Path
from uuid import uuid4

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from . import access, ai_service, config, observability, tenancy, weather
from . import crack, maturity  # noqa: F401  # 旧测试通过 backend.main 打补丁
from .agent.router import router as agent_router
from . import auth as auth_module
from .auth import require_admin
from .routers import batches as batches_router
from .routers import dashboard as dashboard_router
from .routers import admin as admin_router
from .routers import auth as auth_router
from .routers import patrols as patrols_router
from .routers import pesticides as pesticides_router
from .routers import plots as plots_router
from .routers import todos as todos_router
from .db import get_conn, init_db, rows_to_dicts
from .errors import install_error_handlers
from .idempotency import IdempotencyConflict, get as get_idempotent, save as save_idempotent
from .image_validation import ImageValidationError, validate_image
from .maintenance import cleanup as cleanup_data
from .pagination import next_cursor
from .rate_limit import RateLimitExceeded, check as check_rate_limit
from .services import batches as batch_service
from . import tracing
from .services import pesticides as pesticide_service
from .services import patrol_jobs as patrol_job_service
from .services import patrols as patrol_service
from .services import recognition as recognition_service
from .services.safety import SafetyDateError, check_safety as _check_safety
from .schemas import (
    DemoRecognitionIn, JsonList, JsonObject, PatrolReportOut,
    RecognitionHandleIn, RecognitionOut,
)
from .rules import PESTS, validate_knowledge
from .seed import seed_extras_if_missing, seed_if_empty

logger = logging.getLogger(__name__)

# 兼容旧测试/脚本：冷链计算已移到 services.batches，这里保留同名入口。
_cold_chain_for = batch_service.cold_chain_for

BASE_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIR = BASE_DIR / "frontend"
STATIC_DIR = BASE_DIR / "static"

app = FastAPI(title="智慧果园管家 API", version="1.0.0")
install_error_handlers(app)
app.add_middleware(
    CORSMiddleware,
    allow_origins=config.CORS_ORIGINS, allow_methods=["*"], allow_headers=["*"],
    expose_headers=["X-Request-ID", "X-Next-Cursor"],
)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
app.mount("/assets", StaticFiles(directory=FRONTEND_DIR), name="assets")
app.include_router(agent_router)
for _router in (plots_router.router, pesticides_router.router, batches_router.router,
                todos_router.router, dashboard_router.router, patrols_router.router,
                admin_router.router, auth_router.router):
    app.include_router(_router)

_METRICS_SKIP = ("/metrics", "/assets/", "/static/", "/favicon.ico")
_METRIC_ID_RE = re.compile(r"/(?:\d+|[0-9a-fA-F]{8,})(?=/|$)")
_RATE_LIMIT_PATHS = {
    "/api/recognitions",
    "/api/uploads",
    "/api/patrol/jobs",
    "/api/agent/diagnose",
    "/api/auth/login",
    "/api/auth/refresh",
}


def _secure_headers(response, request: Request) -> None:
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault(
        "Permissions-Policy", "geolocation=(), microphone=(), camera=(self)")
    if request.url.scheme == "https":
        response.headers.setdefault(
            "Strict-Transport-Security", "max-age=31536000; includeSubDomains")


def _metric_path(request: Request) -> str:
    route = request.scope.get("route")
    template = getattr(route, "path", None) if route is not None else None
    if template:
        return template
    return _METRIC_ID_RE.sub("/{id}", request.url.path)


@app.middleware("http")
async def _observability_middleware(request: Request, call_next):
    request_id = request.headers.get("X-Request-ID") or uuid4().hex[:12]
    request.state.request_id = request_id
    try:
        identity = auth_module.resolve_identity(request)
    except HTTPException as exc:
        response = JSONResponse(
            status_code=exc.status_code,
            content={
                "code": "unauthorized" if exc.status_code == 401 else "forbidden",
                "message": str(exc.detail),
                "detail": str(exc.detail),
                "request_id": request_id,
            },
            headers={"X-Request-ID": request_id},
        )
        _secure_headers(response, request)
        return response
    request.state.identity = identity
    request.state.tenant_id = identity["tenant"]
    tenant_token = tenancy.use_tenant(identity["tenant"])
    identity_token = access.set_identity(identity)

    path = request.url.path
    if request.method == "POST" and path in _RATE_LIMIT_PATHS:
        client = request.client.host if request.client else "unknown"
        key = f"{identity['tenant']}:{client}:{path}"
        try:
            check_rate_limit(key)
        except RateLimitExceeded as exc:
            access.reset_identity(identity_token)
            tenancy.reset_tenant(tenant_token)
            response = JSONResponse(
                status_code=429,
                content={
                    "code": "rate_limited",
                    "message": str(exc),
                    "detail": str(exc),
                    "request_id": request_id,
                },
                headers={
                    "X-Request-ID": request_id,
                    "Retry-After": str(exc.retry_after),
                },
            )
            _secure_headers(response, request)
            return response
    started = time.perf_counter()
    try:
        if path.startswith(_METRICS_SKIP):
            response = await call_next(request)
            response.headers["X-Request-ID"] = request_id
            _secure_headers(response, request)
            return response
        with tracing.span(
            "http.request",
            **{
                "http.method": request.method,
                "http.route": _metric_path(request),
                "tenant.id": identity["tenant"],
            },
        ) as current:
            try:
                response = await call_next(request)
            except Exception as exc:
                tracing.set_attribute(current, "error", True)
                tracing.set_attribute(current, "error.type", type(exc).__name__)
                observability.metrics.inc(
                    "orchard_http_requests_total", method=request.method,
                    path=_metric_path(request), status="500",
                )
                raise
            tracing.set_attribute(current, "http.status_code", response.status_code)
        elapsed = time.perf_counter() - started
        labels = {"method": request.method, "path": _metric_path(request)}
        observability.metrics.inc("orchard_http_requests_total", status=response.status_code, **labels)
        observability.metrics.observe("orchard_http_request_duration_seconds", elapsed, **labels)
        response.headers["X-Request-ID"] = request_id
        _secure_headers(response, request)
        return response
    finally:
        access.reset_identity(identity_token)
        tenancy.reset_tenant(tenant_token)


@app.on_event("startup")
def _startup() -> None:
    init_db()
    seed_if_empty()
    seed_extras_if_missing()
    if config.CLEANUP_ON_STARTUP:
        try:
            cleanup_data()
            patrol_job_service.mark_stale_jobs()
        except Exception:
            logger.warning("启动清理失败", exc_info=True)
    problems = validate_knowledge()
    if problems:  # 只告警不阻断：数据笔误不能把演示环境拖垮
        logger.warning("知识库自检发现 %d 个问题：%s", len(problems), "；".join(problems))
    weather.warm_up()  # 后台预热天气风险缓存，首个 /api/todos 不再等外部接口


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _today() -> str:
    return date.today().isoformat()


def check_safety(conn, plot_id: int, harvest_date: str) -> dict:
    """计算该地块在指定采收日是否满足所有用药的安全间隔期。

    具体规则在 services.safety 中，HTTP 与 Agent 工具共用；这里只做
    HTTPException 的状态码翻译，保持现有接口行为不变。
    """
    try:
        return _check_safety(conn, plot_id, harvest_date)
    except SafetyDateError as exc:
        raise HTTPException(400, str(exc))


_PATROL_ID_RE = re.compile(r"^[A-Za-z0-9_-]{6,64}$")


def _clean_patrol_id(value: str | None) -> str | None:
    """巡园编号只用于聚合同一批照片，做白名单校验防止拼进 SQL/日志的意外字符。"""
    text = str(value or "").strip()
    if not text:
        return None
    if not _PATROL_ID_RE.fullmatch(text):
        raise HTTPException(400, "巡园编号只允许字母、数字、下划线、连字符（6~64 位）")
    return text


def _qr_payload(trace_code: str, tenant: str | None = None) -> str:
    """二维码内容：配置了 QR_BASE_URL 则为 H5 溯源链接，否则为溯源码本身。"""
    base = config.QR_BASE_URL.rstrip("/")
    if not base:
        return trace_code
    tenant = tenant or tenancy.current_tenant()
    suffix = f"&tenant={tenant}" if tenant and tenant != tenancy.DEFAULT_TENANT else ""
    return f"{base}/trace?code={trace_code}{suffix}"


def _qr_png(data: str) -> bytes:
    import qrcode

    img = qrcode.make(data)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


# ---------------------------------------------------------------------------
# 用药台账
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# 病虫害识别
# ---------------------------------------------------------------------------
@app.post("/api/recognitions", response_model=JsonObject)
async def create_recognition(
    file: UploadFile = File(...),
    plot_id: int | None = Form(None),
    days_to_harvest: int | None = Form(None),
    patrol_id: str | None = Form(None),
    force: bool = Form(False),
    supplement_of: int | None = Form(None),
    idempotency_key: str | None = Header(None, alias="Idempotency-Key"),
):
    data = await file.read()
    clean_patrol_id = _clean_patrol_id(patrol_id)
    fingerprint = (
        hashlib.sha256(data).hexdigest()
        + f":{plot_id}:{days_to_harvest}:{clean_patrol_id}:{force}:{supplement_of}"
    )
    path = "/api/recognitions"
    if idempotency_key:
        try:
            cached = get_idempotent(idempotency_key, "POST", path, fingerprint)
            if cached is not None:
                return cached
        except IdempotencyConflict as exc:
            raise HTTPException(409, str(exc))
    try:
        result = await recognition_service.create_from_upload(
            data,
            filename=file.filename,
            plot_id=plot_id,
            days_to_harvest=days_to_harvest,
            patrol_id=clean_patrol_id,
            force=force,
            supplement_of=supplement_of,
        )
    except recognition_service.RecognitionInputError as exc:
        raise HTTPException(400, str(exc))
    if idempotency_key:
        save_idempotent(idempotency_key, "POST", path, fingerprint, result)
    return result


@app.post("/api/recognitions/demo", response_model=JsonObject)
def create_demo_recognition(payload: DemoRecognitionIn):
    return recognition_service.create_demo(
        pest_class=payload.pest_class,
        confidence=payload.confidence,
        days_to_harvest=payload.days_to_harvest,
        plot_id=payload.plot_id,
        patrol_id=_clean_patrol_id(payload.patrol_id),
    )


@app.get("/api/recognitions", response_model=list[RecognitionOut])
def list_recognitions(
    response: Response,
    plot_id: int | None = None,
    status: str | None = None,
    limit: int = Query(50, le=300),
    before_id: int | None = Query(None, ge=1),
):
    allowed = {"pending", "handled", "ignored", "false_positive"}
    if status and status not in allowed:
        raise HTTPException(400, f"status 取值应为 {' / '.join(sorted(allowed))}")
    with get_conn() as conn:
        sql = ("SELECT r.*, p.name AS plot_name FROM recognitions r "
               "LEFT JOIN plots p ON p.id=r.plot_id ")
        conditions: list[str] = []
        args: list = []
        if plot_id:
            conditions.append("r.plot_id=?")
            args.append(plot_id)
        if status:
            conditions.append("r.status=?")
            args.append(status)
        if before_id:
            conditions.append("r.id<?")
            args.append(before_id)
        owner_condition, owner_args = access.plot_scope("p")
        if owner_condition != "1=1":
            conditions.append(owner_condition)
            args.extend(owner_args)
        if conditions:
            sql += "WHERE " + " AND ".join(conditions) + " "
        sql += "ORDER BY r.id DESC LIMIT ?"
        args.append(limit)
        rows = rows_to_dicts(conn.execute(sql, tuple(args)).fetchall())
    cursor = next_cursor(rows, limit)
    if cursor:
        response.headers["X-Next-Cursor"] = cursor
    return rows


@app.get("/api/patrols/{patrol_id}", response_model=PatrolReportOut)
def get_patrol(patrol_id: str):
    """把同一次巡园上传的多张识别结果聚合成一份现场结论。"""
    if not _PATROL_ID_RE.fullmatch(patrol_id):
        raise HTTPException(400, "巡园编号只允许字母、数字、下划线、连字符（6~64 位）")
    try:
        return patrol_service.get_patrol_report(patrol_id)
    except patrol_service.PatrolNotFoundError as exc:
        raise HTTPException(404, str(exc))


@app.post("/api/recognitions/{rid}/handle", response_model=JsonObject)
def handle_recognition(rid: int, payload: RecognitionHandleIn):
    """识别→处置闭环：按建议用药 / 人工清除（农事）/ 忽略 / 误判。

    - pesticide：复用用药台账校验（登记库 + CAS + 安全间隔期），自动写台账并回链；
    - operation：写一条农事记录并回链；
    - ignore / false_positive：只改状态，不写台账。
    处置后该识别不再出现在「未处置识别」待办中。
    """
    allowed = {"pesticide", "operation", "ignore", "false_positive"}
    if payload.method not in allowed:
        raise HTTPException(400, f"不支持的处置方式：{payload.method}")

    # 纠错类别必须是知识库里的已知类别，否则回流数据不可用
    actual_class = (payload.actual_class or "").strip() or None
    if actual_class and actual_class not in PESTS:
        raise HTTPException(400, f"纠错类别不在知识库中：{actual_class}")

    with get_conn() as conn:
        rec = conn.execute("SELECT * FROM recognitions WHERE id=?", (rid,)).fetchone()
        if not rec:
            raise HTTPException(404, "识别记录不存在")
        if rec["plot_id"] is None:
            if not access.is_admin():
                raise HTTPException(404, "识别记录不存在")
        elif not access.can_access_plot(conn, rec["plot_id"]):
            raise HTTPException(404, "识别记录不存在")
        if rec["status"] != "pending":
            raise HTTPException(409, "该识别已处置，无需重复操作")

        status = "handled"
        pesticide_record_id = None
        operation_id = None
        summary: dict = {}

        if payload.method in ("pesticide", "operation"):
            if not rec["plot_id"]:
                raise HTTPException(400, "该识别未关联地块，无法写入台账；请先选择地块或改用「忽略」")
            if payload.method == "pesticide":
                if not payload.pesticide_name and not payload.cas_no:
                    raise HTTPException(400, "用药处置需提供药剂名称或 CAS 编号")
                written = pesticide_service.write_pesticide(
                    conn,
                    plot_id=rec["plot_id"],
                    pesticide_name=payload.pesticide_name or "",
                    cas_no=payload.cas_no,
                    dosage=payload.dosage,
                    dilution=payload.dilution,
                    application_method=payload.application_method,
                    operator=payload.operator,
                    apply_time=payload.apply_time,
                    days_to_harvest=payload.days_to_harvest,
                )
                pesticide_record_id = written["id"]
                summary = written
            else:
                op_date = payload.operation_date or _today()
                detail = dict(payload.detail)
                detail.setdefault("recognition_id", rid)
                detail.setdefault("detected_class", rec["detected_class"])
                cur = conn.execute(
                    "INSERT INTO farm_operations(plot_id, operation_type, operator, operation_date, detail, images, created_at) "
                    "VALUES (?,?,?,?,?,?,?)",
                    (rec["plot_id"], payload.operation_type or "人工清除", payload.operator, op_date,
                     json.dumps(detail, ensure_ascii=False), json.dumps(payload.images),
                     datetime.now().isoformat(timespec="seconds")),
                )
                operation_id = cur.lastrowid
                summary = {"id": operation_id, "operation_type": payload.operation_type or "人工清除",
                           "operation_date": op_date}
        elif payload.method == "ignore":
            status = "ignored"
        else:  # false_positive
            status = "false_positive"

        handled_at = datetime.now().isoformat(timespec="seconds")
        conn.execute(
            "UPDATE recognitions SET status=?, handled_at=?, handle_method=?, handle_note=?, "
            "pesticide_record_id=?, operation_id=?, actual_class=? WHERE id=?",
            (status, handled_at, payload.method, payload.note,
             pesticide_record_id, operation_id, actual_class, rid),
        )
        return {
            "id": rid,
            "status": status,
            "handle_method": payload.method,
            "handled_at": handled_at,
            "pesticide_record_id": pesticide_record_id,
            "operation_id": operation_id,
            "actual_class": actual_class,
            "detected_class": rec["detected_class"],
            "summary": summary,
        }


@app.get("/api/recognitions/corrections", response_model=JsonObject)
def list_corrections(limit: int = Query(500, le=2000)):
    """人工纠错样本：可直接作为评测集或微调数据（detected_class → actual_class）。

    只返回写了实际类别的记录；仅标「误判」但没选正确类别的不算纠错样本。
    """
    with get_conn() as conn:
        scope, scope_args = access.child_scope("plot_id")
        rows = rows_to_dicts(conn.execute(
            "SELECT id, plot_id, image_url, detected_class, actual_class, confidence, "
            "handle_note, handled_at, created_at FROM recognitions "
            f"WHERE actual_class IS NOT NULL AND actual_class != detected_class AND {scope} "
            "ORDER BY handled_at DESC LIMIT ?", (*scope_args, limit)).fetchall())
    return {"count": len(rows), "rows": rows}


@app.get("/api/pests", response_model=JsonList)
def list_pests():
    return [{"name": k, **v} for k, v in PESTS.items()]


# ---------------------------------------------------------------------------
# 采收批次与溯源
# ---------------------------------------------------------------------------
@app.post("/api/uploads", response_model=JsonObject)
async def upload_file(
    file: UploadFile = File(...),
    idempotency_key: str | None = Header(None, alias="Idempotency-Key"),
):
    """通用图片上传：农残报告、成熟度佐证等复用。"""
    data = await file.read(config.MAX_UPLOAD_MB * 1024 * 1024 + 1)
    try:
        meta = await run_in_threadpool(validate_image, data)
    except ImageValidationError as exc:
        raise HTTPException(400, str(exc))
    fingerprint = hashlib.sha256(data).hexdigest()
    path = "/api/uploads"
    if idempotency_key:
        try:
            cached = get_idempotent(idempotency_key, "POST", path, fingerprint)
            if cached is not None:
                return cached
        except IdempotencyConflict as exc:
            raise HTTPException(409, str(exc))
    url, saved_path = await run_in_threadpool(ai_service.save_image, data, meta["suffix"])
    result = {"url": url, "path": saved_path}
    if idempotency_key:
        save_idempotent(idempotency_key, "POST", path, fingerprint, result)
    return result


@app.get("/api/batches/{batch_no}/qrcode")
def batch_qrcode(batch_no: str):
    """返回批次二维码 PNG：内容为溯源码（或 QR_BASE_URL 配置的溯源链接）。"""
    trace_code = batch_service.batch_trace_code(batch_no)
    return Response(
        content=_qr_png(_qr_payload(trace_code, tenancy.current_tenant())),
        media_type="image/png",
        headers={"Cache-Control": "max-age=3600"},
    )


# ---------------------------------------------------------------------------
# 今日待办
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# 数据看板
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# 可观测性：Prometheus 文本 + 调用用量摘要
# ---------------------------------------------------------------------------
def _read_jsonl(path: str | Path) -> list[dict]:
    p = Path(path)
    if not p.exists():
        return []
    rows: list[dict] = []
    try:
        with p.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                    if isinstance(row, dict):
                        rows.append(row)
                except ValueError:
                    continue
    except OSError:
        return []
    return rows


def _recent(rows: list[dict], days: int) -> list[dict]:
    cutoff = time.time() - days * 86400
    out = []
    for row in rows:
        raw = str(row.get("ts") or "")
        try:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if dt.timestamp() >= cutoff:
                out.append(row)
        except (TypeError, ValueError):
            continue
    return out


def _p95(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return round(ordered[min(len(ordered) - 1, int(len(ordered) * 0.95))], 2)


@app.get("/healthz", response_model=JsonObject)
def healthz():
    return {"status": "ok", "time": datetime.now().isoformat(timespec="seconds")}


@app.get("/readyz", response_model=JsonObject)
def readyz():
    try:
        with get_conn() as conn:
            conn.execute("SELECT 1").fetchone()
    except Exception as exc:
        raise HTTPException(503, f"数据库不可用：{type(exc).__name__}")
    return {"status": "ready", "db": "ok"}


@app.get("/metrics", dependencies=[Depends(require_admin)])
def metrics_endpoint():
    return Response(observability.metrics.render(), media_type="text/plain; version=0.0.4")


@app.get("/api/admin/usage", response_model=JsonObject, dependencies=[Depends(require_admin)])
def admin_usage(days: int = Query(7, ge=1, le=90)):
    """本地/单机演示用的用量摘要：识别调用、token、延迟、Agent 轨迹。"""
    vision = _recent(_read_jsonl(config.VISION_METRICS_LOG), days)
    agent = _recent(_read_jsonl(config.AGENT_TRACE_LOG), days)

    latencies = [float(r.get("latency_ms") or 0) for r in vision if r.get("latency_ms") is not None]
    vision_tokens = {
        key: int(sum(float(r.get(key) or 0) for r in vision))
        for key in ("prompt_tokens", "completion_tokens", "total_tokens", "image_tokens")
    }
    vision_summary = {
        "calls": len(vision),
        "errors": sum(1 for r in vision if r.get("status") not in (None, "ok")),
        "by_purpose": dict(Counter(r.get("purpose") or "unknown" for r in vision)),
        "by_status": dict(Counter(r.get("status") or "unknown" for r in vision)),
        "by_model": dict(Counter(r.get("model") or "unknown" for r in vision)),
        "tokens": vision_tokens,
        "image_pixels": int(sum(float(r.get("image_pixels") or 0) for r in vision)),
        "avg_latency_ms": round(sum(latencies) / len(latencies), 2) if latencies else 0.0,
        "p95_latency_ms": _p95(latencies),
    }

    runs = {r.get("trace_id") for r in agent if r.get("event") == "run_start"}
    finals = sum(1 for r in agent if r.get("event") == "final")
    fallbacks = sum(1 for r in agent if r.get("event") == "fallback")
    tool_rows = [r for r in agent if r.get("event") == "tool"]
    planner_rows = [r for r in agent if r.get("event") == "planner"]
    agent_tokens = sum(
        int((r.get("tokens") or {}).get("total_tokens") or 0) for r in planner_rows
    )
    agent_summary = {
        "runs": len(runs),
        "finals": finals,
        "fallbacks": fallbacks,
        "tools": len(tool_rows),
        "by_tool": dict(Counter(r.get("tool") or "unknown" for r in tool_rows)),
        "planner_calls": len(planner_rows),
        "planner_tokens": agent_tokens,
        "avg_tool_latency_ms": round(
            sum(float(r.get("latency_ms") or 0) for r in tool_rows) / len(tool_rows), 2
        ) if tool_rows else 0.0,
    }

    return {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "days": days,
        "files": {
            "vision": str(config.VISION_METRICS_LOG),
            "agent": str(config.AGENT_TRACE_LOG),
        },
        "vision": vision_summary,
        "agent": agent_summary,
        "metrics": observability.metrics.snapshot(),
    }


# ---------------------------------------------------------------------------
# 页面
# ---------------------------------------------------------------------------
_NO_CACHE = {"Cache-Control": "no-cache, no-store, must-revalidate"}


@app.get("/")
def index():
    # 演示/开发时改完前端能立刻生效，避免浏览器继续用旧的 mobile.js
    return FileResponse(FRONTEND_DIR / "mobile.html", headers=_NO_CACHE)


@app.get("/dashboard")
def dashboard_page():
    return FileResponse(FRONTEND_DIR / "dashboard.html", headers=_NO_CACHE)


@app.get("/trace")
def trace_page():
    return FileResponse(FRONTEND_DIR / "trace.html", headers=_NO_CACHE)


@app.get("/admin")
def admin_page():
    return FileResponse(FRONTEND_DIR / "admin.html", headers=_NO_CACHE)
