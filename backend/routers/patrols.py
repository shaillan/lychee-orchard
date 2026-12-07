"""巡园异步任务路由：提交、轮询、SSE 进度、取消。"""
from __future__ import annotations

import asyncio
import hashlib
import json

from fastapi import APIRouter, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool

from ..schemas import PatrolJobListOut, PatrolJobOut
from ..idempotency import IdempotencyConflict, get as get_idempotent, save as save_idempotent
from ..image_validation import ImageValidationError, validate_image
from ..services import patrol_jobs as job_service

router = APIRouter(prefix="/api/patrol", tags=["patrol"])

_TERMINAL = {"succeeded", "failed", "cancelled"}


@router.post("/jobs", response_model=PatrolJobOut)
async def create_patrol_job(
    files: list[UploadFile] = File(...),
    plot_id: int | None = Form(None),
    days_to_harvest: int | None = Form(None),
    force: bool = Form(False),
    patrol_id: str | None = Form(None),
    idempotency_key: str | None = Header(None, alias="Idempotency-Key"),
):
    payload: list[tuple[str, bytes]] = []
    for upload in files:
        data = await upload.read(job_service.MAX_FILE_BYTES + 1)
        if len(data) > job_service.MAX_FILE_BYTES:
            raise HTTPException(
                413, f"单张图片不能超过 {job_service.MAX_FILE_BYTES // (1024 * 1024)}MB")
        try:
            await run_in_threadpool(validate_image, data)
        except ImageValidationError as exc:
            raise HTTPException(400, f"{upload.filename or '图片'}：{exc}")
        payload.append((upload.filename or "", data))
    fingerprint = hashlib.sha256(
        f"{plot_id}:{days_to_harvest}:{force}:{patrol_id}".encode("utf-8")
    ).hexdigest()
    for filename, data in payload:
        fingerprint += ":" + hashlib.sha256(data).hexdigest()
    path = "/api/patrol/jobs"
    if idempotency_key:
        try:
            cached = get_idempotent(idempotency_key, "POST", path, fingerprint)
            if cached is not None:
                return cached
        except IdempotencyConflict as exc:
            raise HTTPException(409, str(exc))
    try:
        result = job_service.create_job(
            payload,
            plot_id=plot_id,
            days_to_harvest=days_to_harvest,
            force=force,
            patrol_id=patrol_id,
        )
    except job_service.PatrolJobError as exc:
        raise HTTPException(400, str(exc))
    if idempotency_key:
        save_idempotent(idempotency_key, "POST", path, fingerprint, result)
    return result


@router.get("/jobs", response_model=PatrolJobListOut)
def list_patrol_jobs(limit: int = 20):
    return {"jobs": job_service.list_jobs(limit)}


@router.get("/jobs/{job_id}", response_model=PatrolJobOut)
def get_patrol_job(job_id: str):
    try:
        return job_service.get_job(job_id)
    except job_service.PatrolJobNotFoundError as exc:
        raise HTTPException(404, str(exc))


@router.post("/jobs/{job_id}/cancel", response_model=PatrolJobOut)
def cancel_patrol_job(job_id: str):
    try:
        return job_service.cancel_job(job_id)
    except job_service.PatrolJobNotFoundError as exc:
        raise HTTPException(404, str(exc))


@router.get("/jobs/{job_id}/events")
async def patrol_job_events(job_id: str):
    """SSE 进度流；任务结束或客户端断开后生成器自然结束。"""
    try:
        job_service.get_job(job_id)
    except job_service.PatrolJobNotFoundError as exc:
        raise HTTPException(404, str(exc))

    async def events():
        last = None
        while True:
            try:
                job = job_service.get_job(job_id)
            except job_service.PatrolJobNotFoundError:
                yield "event: error\ndata: {\"error\":\"job_not_found\"}\n\n"
                return
            snapshot = {
                key: job[key]
                for key in ("job_id", "patrol_id", "status", "total", "done",
                            "failed", "error", "report")
            }
            text = json.dumps(snapshot, ensure_ascii=False)
            if text != last:
                yield f"data: {text}\n\n"
                last = text
            if job["status"] in _TERMINAL:
                yield "event: done\ndata: {}\n\n"
                return
            await asyncio.sleep(0.5)

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
