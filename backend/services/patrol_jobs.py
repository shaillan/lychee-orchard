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

from .. import patrol, tenancy
from . import patrols as patrol_service
from . import recognition as recognition_service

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

    job_id = "pj_" + uuid.uuid4().hex[:16]
    tenant = tenancy.current_tenant()
    job = {
        "job_id": job_id,
        "tenant_id": tenant,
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
        "_created_ts": time.time(),
        "_finished_ts": None,
    }
    with _LOCK:
        _cleanup_locked()
        _JOBS[job_id] = job
    thread = threading.Thread(
        target=_run_job,
        args=(job_id, files, plot_id, days_to_harvest, force, patrol_id, tenant),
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


def _run_job(
    job_id: str,
    files: list[tuple[str, bytes]],
    plot_id: int | None,
    days_to_harvest: int | None,
    force: bool,
    patrol_id: str,
    tenant: str,
) -> None:
    tenant_token = tenancy.use_tenant(tenant)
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
        tenancy.reset_tenant(tenant_token)


def get_job(job_id: str) -> dict:
    tenant = tenancy.current_tenant()
    with _LOCK:
        job = _JOBS.get(job_id)
        if not job or job.get("tenant_id") != tenant:
            raise PatrolJobNotFoundError("巡园任务不存在或已过期")
        return _snapshot(job)


def list_jobs(limit: int = 20) -> list[dict]:
    tenant = tenancy.current_tenant()
    with _LOCK:
        jobs = sorted(
            (job for job in _JOBS.values() if job.get("tenant_id") == tenant),
            key=lambda job: job["_created_ts"], reverse=True,
        )
        return [_snapshot(job) for job in jobs[: max(1, min(limit, 100))]]


def cancel_job(job_id: str) -> dict:
    tenant = tenancy.current_tenant()
    with _LOCK:
        job = _JOBS.get(job_id)
        if not job or job.get("tenant_id") != tenant:
            raise PatrolJobNotFoundError("巡园任务不存在或已过期")
        if job["status"] in ("queued", "running"):
            job["cancelled"] = True
            job["updated_at"] = _now()
        return _snapshot(job)
