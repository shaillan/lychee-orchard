"""视觉调用成本埋点：每次 HTTP 调用写一行 JSONL。

只记录统计所需字段（调用次数、图片像素、token、耗时、用途），
不写图片 base64、不写 Key、不写完整响应体，避免日志膨胀和泄露。

日志默认落在 logs/vision_calls.jsonl（已 gitignore），10MB 轮转、保留 5 份。
用 `tools/cost_report.py` 聚合，或直接 `jq` 统计。
"""
from __future__ import annotations

import hashlib
import io
import json
import logging
import threading
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

from . import config
from .observability import metrics

_logger: logging.Logger | None = None
_init_lock = threading.Lock()


def _get_logger() -> logging.Logger:
    global _logger
    if _logger is not None:
        return _logger
    with _init_lock:
        if _logger is not None:
            return _logger
        logger = logging.getLogger("vision_calls")
        logger.setLevel(logging.INFO)
        logger.propagate = False
        if not logger.handlers:
            path = Path(config.VISION_METRICS_LOG)
            path.parent.mkdir(parents=True, exist_ok=True)
            handler = RotatingFileHandler(
                path, maxBytes=10 * 1024 * 1024, backupCount=5, encoding="utf-8",
            )
            handler.setFormatter(logging.Formatter("%(message)s"))
            logger.addHandler(handler)
        _logger = logger
        return logger


def record_call(**fields) -> None:
    """写一行调用记录并更新进程内指标；任何异常都不能影响识别主流程。"""
    try:
        metrics.on_vision_call(fields)
    except Exception:
        pass
    if not config.VISION_METRICS:
        return
    fields.setdefault("ts", datetime.now().isoformat(timespec="milliseconds"))
    try:
        _get_logger().info(json.dumps(fields, ensure_ascii=False, default=str))
    except Exception:  # 磁盘满 / 权限问题时静默降级
        pass


def image_meta(image_bytes: bytes) -> dict:
    """图片大小、hash 和像素；Pillow 解不出来时只返回大小和 hash。"""
    meta = {
        "image_bytes": len(image_bytes),
        "image_sha256": hashlib.sha256(image_bytes).hexdigest(),
    }
    try:
        from PIL import Image

        with Image.open(io.BytesIO(image_bytes)) as img:
            width, height = img.size
        meta["image_width"] = width
        meta["image_height"] = height
        meta["image_pixels"] = width * height
    except Exception:
        pass
    return meta
