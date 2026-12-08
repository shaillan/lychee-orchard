"""识别创建服务：画质门控、调用视觉链路、补拍融合、落库。"""
from __future__ import annotations

import json
from pathlib import Path

from starlette.concurrency import run_in_threadpool

from .. import access, ai_service, config, photo_quality
from ..db import get_conn
from ..image_validation import ImageValidationError, validate_image
from ..repositories.recognitions import insert_recognition
from ..rules import build_suggestion
from .plots import plot_or_404


class RecognitionInputError(ValueError):
    """上传内容不合法；路由层翻译成 400。"""


def quality_blocked_result(quality: dict, days_to_harvest: int | None) -> dict:
    """画质不合格：直接给重拍建议，不调用模型、不落库。"""
    labels = "、".join(quality.get("labels") or []) or "画质不合格"
    suggestion = build_suggestion("无法判断", 0.0, days_to_harvest)
    suggestion["text"] = (
        f"这张照片{labels}，先别急着识别。{quality.get('advice') or '请重新拍摄。'}"
    )
    suggestion["warnings"] = ["为避免误判，本次没有调用云端识别，也没有计入识别记录。"]
    return {
        "id": None,
        "blocked": True,
        "quality": quality,
        "pest_class": "无法判断",
        "confidence": 0.0,
        "bbox": None,
        "source": "quality_blocked",
        "is_mock": False,
        "verification": {"status": "skipped", "reason": "quality_blocked", "model": None},
        "suggestion": suggestion,
        "request_id": None,
        "calls": 0,
        "usage": {},
        "status": None,
        "plot_id": None,
        "patrol_id": None,
    }


def merge_supplement(prior_id: int, result: dict, days_to_harvest: int | None) -> dict:
    """把补拍结果与首张结论融合；首张不存在时保持补拍结果不变。"""
    with get_conn() as conn:
        row = conn.execute(
            "SELECT detected_class, confidence, suggestion_json FROM recognitions WHERE id=?",
            (prior_id,),
        ).fetchone()
    if not row:
        return result
    try:
        prior_suggestion = json.loads(row["suggestion_json"] or "{}")
    except (TypeError, ValueError):
        prior_suggestion = {}
    prior = {
        "pest_class": row["detected_class"],
        "confidence": row["confidence"],
        "quality": prior_suggestion.get("photo_quality"),
    }
    secondary = {"pest_class": result["pest_class"], "confidence": result["confidence"]}
    merged = ai_service.combine_views(prior, secondary)

    suggestion = build_suggestion(merged["pest_class"], merged["confidence"], days_to_harvest)
    if merged["status"] != "agree":
        suggestion.setdefault("warnings", []).append(merged["reason"])
    result["pest_class"] = merged["pest_class"]
    result["confidence"] = merged["confidence"]
    result["suggestion"] = suggestion
    result["supplement_of"] = prior_id
    result["views"] = {
        "status": merged["status"],
        "reason": merged["reason"],
        "primary": {
            "pest_class": prior["pest_class"],
            "confidence": prior["confidence"],
            "quality": prior.get("quality"),
        },
        "secondary": secondary,
    }
    return result


async def create_from_upload(
    data: bytes,
    *,
    filename: str | None,
    plot_id: int | None,
    days_to_harvest: int | None,
    patrol_id: str | None,
    force: bool,
    supplement_of: int | None,
) -> dict:
    if not data:
        raise RecognitionInputError("图片为空")
    if plot_id is not None:
        with get_conn() as conn:
            plot_or_404(conn, plot_id)
    try:
        meta = await run_in_threadpool(validate_image, data)
    except ImageValidationError as exc:
        raise RecognitionInputError(str(exc))
    suffix = meta["suffix"]
    if Path(filename or "").suffix.lower() in {".jpeg", ".jfif"}:
        suffix = ".jpg"

    quality = await run_in_threadpool(photo_quality.assess, data)
    if config.PHOTO_QUALITY_ENABLED and not quality["ok"] and not force:
        return quality_blocked_result(quality, days_to_harvest)

    # 识别链路内部是同步 httpx 调用，丢线程池，避免阻塞事件循环。
    url, _ = await run_in_threadpool(ai_service.save_image, data, suffix)
    result = await run_in_threadpool(ai_service.recognize, data, plot_id, days_to_harvest)
    result["quality"] = quality

    if supplement_of:
        result = merge_supplement(supplement_of, result, days_to_harvest)

    with get_conn() as conn:
        result["suggestion"]["photo_quality"] = quality
        result["id"] = insert_recognition(
            conn,
            plot_id=plot_id,
            user_id=access.current().get("subject") or "farmer_01",
            image_url=url,
            result=result,
            patrol_id=patrol_id,
        )
    result["image_url"] = url
    result["status"] = "pending"
    result["plot_id"] = plot_id
    result["patrol_id"] = patrol_id
    return result


def create_demo(
    *,
    pest_class: str,
    confidence: float,
    days_to_harvest: int | None,
    plot_id: int | None,
    patrol_id: str | None,
) -> dict:
    if plot_id is not None:
        with get_conn() as conn:
            plot_or_404(conn, plot_id)
    result = ai_service.recognize_known(pest_class, confidence, days_to_harvest)
    with get_conn() as conn:
        result["id"] = insert_recognition(
            conn,
            plot_id=plot_id,
            user_id="demo",
            image_url="",
            result=result,
            patrol_id=patrol_id,
        )
    result["status"] = "pending"
    result["plot_id"] = plot_id
    result["patrol_id"] = patrol_id
    return result
