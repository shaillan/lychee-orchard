"""Agent 运行记录服务：把一次诊断的摘要和轨迹落到 SQLite。"""
from __future__ import annotations

import logging
from datetime import datetime

from .. import config
from ..db import get_conn
from ..repositories import agent as repo

logger = logging.getLogger(__name__)


def save_run(response, events: list[dict], *, recognition_id: int | None = None,
             plot_id: int | None = None) -> None:
    if not config.AGENT_PERSIST_RUNS:
        return
    try:
        total_tokens = int((response.usage or {}).get("total_tokens") or 0)
        with get_conn() as conn:
            repo.upsert_run(
                conn,
                trace_id=response.trace_id,
                recognition_id=recognition_id,
                plot_id=plot_id,
                status=response.status,
                fallback_used=bool(response.fallback_used),
                fallback_reason=response.fallback_reason,
                steps=response.steps,
                planner_mode=response.planner.mode,
                prompt_version=response.planner.prompt_version,
                llm_calls=response.planner.llm_calls,
                repairs=response.planner.repairs,
                latency_ms=response.latency_ms,
                total_tokens=total_tokens,
                answer=response.answer.model_dump(mode="json"),
                created_at=datetime.now().isoformat(timespec="seconds"),
            )
            repo.replace_steps(conn, response.trace_id, events)
    except Exception:
        # 运行记录失败不能影响诊断结果本身
        logger.warning("Agent 运行记录写入失败", exc_info=True)


def get_run(trace_id: str) -> dict | None:
    with get_conn() as conn:
        return repo.get_run(conn, trace_id)


def list_runs(limit: int = 50) -> list[dict]:
    with get_conn() as conn:
        return repo.list_runs(conn, limit)
