"""巡园长任务：内存作业队列 + 后台线程。

单 worker 演示环境的轻量实现：
- 上传接口立即返回 job_id，识别在后台线程逐张执行；
- 状态、进度、逐张结果和最终巡园报告可轮询，也可用 SSE 订阅；
- 作业只保存在进程内，重启丢失；多 worker 需要换成 Redis/数据库队列。
"""
from __future__ import annotations

import asyncio
import copy
import re
import threading
import time
import uuid
from datetime import datetime

from .. import access, patrol, tenancy
from ..db import get_conn
from ..repositories import patrol_jobs as job_repo
from . import patrols as patrol_service
from . import recognition as recognition_service
from .plots import PlotNotFoundError, plot_or_404

MAX_FILES = 9
MAX_FILE_BYTES = 10 * 1024 * 1024
JOB_TTL_SECONDS = 3600
MAX_JOBS = 50
_PATROL_ID_RE = re.compile(r"^[A-Za-z0-9_-]{6,64}$")

_LOCK = threading.Lock()
_JOBS: dict[str, dict] = {}


class PatrolJobError(ValueError):
    pass


class PatrolJobNotFoundError(LookupError):
    pass


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _cleanup_locked() -> None:
    cutoff = time.time() - JOB_TTL_SECONDS
    stale = [
        job_id for job_id, job in _JOBS.items()
        if job.get("_finished_ts") and job["_finished_ts"] < cutoff
    ]
    for job_id in stale:
        _JOBS.pop(job_id, None)
    if len(_JOBS) <= MAX_JOBS:
        return
    finished = sorted(
        (job for job in _JOBS.values() if job.get("_finished_ts")),
        key=lambda job: job["_finished_ts"],
    )
    for job in finished[: max(0, len(_JOBS) - MAX_JOBS)]:
        _JOBS.pop(job["job_id"], None)


def _snapshot(job: dict) -> dict:
    out = {
        key: copy.deepcopy(value)
        for key, value in job.items()
        if not key.startswith("_")
    }
    return out


def create_job(
    files: list[tuple[str, bytes]],
    *,
    plot_id: int | None = None,
    days_to_harvest: int | None = None,
    force: bool = False,
    patrol_id: str | None = None,
) -> dict:
    if not files:
        raise PatrolJobError("请至少上传一张照片")
    if len(files) > MAX_FILES:
        raise PatrolJobError(f"一次最多 {MAX_FILES} 张照片")
    for filename, data in files:
        if not data:
            raise PatrolJobError(f"图片为空：{filename or '未命名'}")
        if len(data) > MAX_FILE_BYTES:
            raise PatrolJobError(f"单张图片不能超过 {MAX_FILE_BYTES // (1024 * 1024)}MB")

    patrol_id = (patrol_id or "").strip() or ("p" + uuid.uuid4().hex[:12])
    if not _PATROL_ID_RE.fullmatch(patrol_id):
        raise PatrolJobError("巡园编号只允许字母、数字、下划线、连字符（6~64 位）")
    if plot_id is not None:
        try:
            with get_conn() as conn:
                plot_or_404(conn, plot_id)
        except PlotNotFoundError as exc:
            raise PatrolJobError(str(exc))

    job_id = "pj_" + uuid.uuid4().hex[:16]
    tenant = tenancy.current_tenant()
    identity = access.current()
    job = {
        "job_id": job_id,
        "tenant_id": tenant,
        "user_id": access.user_id(),
        "patrol_id": patrol_id,
        "status": "queued",
        "total": len(files),
        "done": 0,
        "failed": 0,
        "results": [],
        "failures": [],
        "report": None,
        "error": None,
        "created_at": _now(),
        "updated_at": _now(),
        "cancelled": False,
        "_identity": identity,
        "_created_ts": time.time(),
        "_finished_ts": None,
    }
    with _LOCK:
        _cleanup_locked()
        _JOBS[job_id] = job
    with get_conn() as conn:
        job_repo.upsert(conn, job)
    thread = threading.Thread(
        target=_run_job,
        args=(job_id, files, plot_id, days_to_harvest, force, patrol_id, tenant, identity),
        name=f"patrol-{job_id}",
        daemon=True,
    )
    thread.start()
    return _snapshot(job)


def _update(job_id: str, **fields) -> None:
    with _LOCK:
        job = _JOBS.get(job_id)
        if not job:
            return
        job.update(fields)
        job["updated_at"] = _now()
        snapshot = dict(job)
    try:
        with get_conn() as conn:
            job_repo.upsert(conn, snapshot)
    except Exception:
        pass


def _run_job(
    job_id: str,
    files: list[tuple[str, bytes]],
    plot_id: int | None,
    days_to_harvest: int | None,
    force: bool,
    patrol_id: str,
    tenant: str,
    identity: dict,
) -> None:
    tenant_token = tenancy.use_tenant(tenant)
    identity_token = access.set_identity(identity)
    _update(job_id, status="running")
    try:
        for index, (filename, data) in enumerate(files):
            with _LOCK:
                job = _JOBS.get(job_id)
                if not job or job.get("cancelled"):
                    break
            try:
                result = asyncio.run(recognition_service.create_from_upload(
                    data,
                    filename=filename,
                    plot_id=plot_id,
                    days_to_harvest=days_to_harvest,
                    patrol_id=patrol_id,
                    force=force,
                    supplement_of=None,
                ))
                with _LOCK:
                    job = _JOBS.get(job_id)
                    if job:
                        job["results"].append(result)
            except Exception as exc:  # 单张失败不中断整次巡园
                with _LOCK:
                    job = _JOBS.get(job_id)
                    if job:
                        job["failures"].append({
                            "filename": filename,
                            "error": f"{type(exc).__name__}: {exc}",
                        })
                        job["failed"] = len(job["failures"])
            _update(job_id, done=index + 1)

        with _LOCK:
            job = _JOBS.get(job_id)
            cancelled = bool(job and job.get("cancelled"))
            failures = len(job["failures"]) if job else 0
            results = len(job["results"]) if job else 0

        if cancelled:
            _update(job_id, status="cancelled", _finished_ts=time.time())
            return

        try:
            report = patrol_service.get_patrol_report(patrol_id)
        except patrol_service.PatrolNotFoundError:
            report = patrol.build_patrol_report([], {}, patrol_id)

        if results == 0 and failures:
            _update(job_id, status="failed", report=report,
                    error="所有照片都识别失败，请查看 failures",
                    _finished_ts=time.time())
        else:
            _update(job_id, status="succeeded", report=report,
                    _finished_ts=time.time())
    except Exception as exc:
        _update(job_id, status="failed", error=f"{type(exc).__name__}: {exc}",
                _finished_ts=time.time())
    finally:
        access.reset_identity(identity_token)
        tenancy.reset_tenant(tenant_token)


def _visible(job: dict, tenant: str) -> bool:
    if job.get("tenant_id") != tenant:
        return False
    if access.is_admin():
        return True
    return job.get("user_id") == access.user_id()


def get_job(job_id: str) -> dict:
    tenant = tenancy.current_tenant()
    with _LOCK:
        job = _JOBS.get(job_id)
        if job and _visible(job, tenant):
            return _snapshot(job)
    with get_conn() as conn:
        row = job_repo.get(conn, job_id)
        if not row:
            raise PatrolJobNotFoundError("巡园任务不存在或已过期")
        if row.get("user_id") != access.user_id() and not access.is_admin():
            raise PatrolJobNotFoundError("巡园任务不存在或已过期")
        if row["status"] in ("queued", "running"):
            row["status"] = "failed"
            row["error"] = "服务重启，任务已中断"
            row["updated_at"] = _now()
            job_repo.upsert(conn, row)
        return row


def list_jobs(limit: int = 20) -> list[dict]:
    with get_conn() as conn:
        return job_repo.list_jobs(
            conn, user_id=access.user_id(), admin=access.is_admin(),
            limit=max(1, min(limit, 100)),
        )


def cancel_job(job_id: str) -> dict:
    tenant = tenancy.current_tenant()
    with _LOCK:
        job = _JOBS.get(job_id)
        if job and _visible(job, tenant):
            if job["status"] in ("queued", "running"):
                job["cancelled"] = True
                job["status"] = "cancelled"
                job["updated_at"] = _now()
            snapshot = _snapshot(job)
        else:
            snapshot = None
    if snapshot is not None:
        with get_conn() as conn:
            job_repo.upsert(conn, {**snapshot, "user_id": snapshot.get("user_id")})
        return snapshot
    with get_conn() as conn:
        row = job_repo.get(conn, job_id)
        if not row or (row.get("user_id") != access.user_id() and not access.is_admin()):
            raise PatrolJobNotFoundError("巡园任务不存在或已过期")
        if row["status"] in ("queued", "running"):
            row["status"] = "cancelled"
            row["error"] = "用户取消"
            row["updated_at"] = _now()
            job_repo.upsert(conn, row)
        return row


def mark_stale_jobs() -> int:
    with get_conn() as conn:
        return job_repo.mark_incomplete_failed(conn, _now())
