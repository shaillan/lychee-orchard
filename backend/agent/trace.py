"""Agent 运行轨迹：一行一个 JSON 事件，按 trace_id 串联。

复用 vision_log 的 RotatingFileHandler 模式；不写数据库、不记录图片或密钥。
"""
from __future__ import annotations

import json
import logging
import threading
import uuid
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

from .. import config
from ..observability import metrics

_logger: logging.Logger | None = None
_lock = threading.Lock()

_DROP_KEYS = {"image", "image_url", "image_base64", "base64", "api_key", "authorization", "handle_note"}


def new_trace_id() -> str:
    return uuid.uuid4().hex[:16]


def _clean(value, depth: int = 0):
    if depth > 4:
        return "…"
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if str(key).lower() in _DROP_KEYS:
                continue
            out[str(key)] = _clean(item, depth + 1)
        return out
    if isinstance(value, (list, tuple)):
        return [_clean(item, depth + 1) for item in value[:20]]
    if isinstance(value, str):
        return value if len(value) <= 500 else value[:500] + "…"
    return value


def _get_logger() -> logging.Logger:
    global _logger
    if _logger is not None:
        return _logger
    with _lock:
        if _logger is not None:
            return _logger
        logger = logging.getLogger("agent_traces")
        logger.setLevel(logging.INFO)
        logger.propagate = False
        if not logger.handlers:
            path = Path(config.AGENT_TRACE_LOG)
            path.parent.mkdir(parents=True, exist_ok=True)
            handler = RotatingFileHandler(
                path, maxBytes=10 * 1024 * 1024, backupCount=5, encoding="utf-8",
            )
            handler.setFormatter(logging.Formatter("%(message)s"))
            logger.addHandler(handler)
        _logger = logger
        return logger


class TraceWriter:
    def __init__(self, trace_id: str | None = None, *, path: str | None = None,
                 enabled: bool | None = None):
        self.trace_id = trace_id or new_trace_id()
        self.path = path
        self.enabled = config.AGENT_TRACE if enabled is None else bool(enabled)
        self.events: list[dict] = []

    def event(self, event: str, *, step: int | None = None, tool: str | None = None,
              args: dict | None = None, result: dict | str | None = None,
              latency_ms: int | None = None, tokens: dict | None = None,
              error: dict | str | None = None, extra: dict | None = None) -> dict:
        record = {
            "ts": datetime.now().isoformat(timespec="milliseconds"),
            "trace_id": self.trace_id,
            "event": event,
            "step": step,
            "tool": tool,
            "args": _clean(args or {}),
            "result_summary": _clean(result),
            "latency_ms": latency_ms,
            "tokens": _clean(tokens or {}),
            "error": _clean(error),
            "extra": _clean(extra or {}),
        }
        self.events.append(record)
        try:
            metrics.on_agent_event(record)
        except Exception:
            pass
        if self.enabled:
            try:
                _get_logger().info(json.dumps(record, ensure_ascii=False, default=str))
            except Exception:
                pass
        return record

    def close(self) -> None:
        return None
