"""识别记录的只读视图，供 Agent 工具复用。"""
from __future__ import annotations

import json

from .. import access
from ..rules import build_suggestion


def _compact_suggestion(suggestion: dict) -> dict:
    """只保留 planner 需要的字段，避免把整段建议文本塞进上下文。"""
    return {
        "pest_class": suggestion.get("pest_class") or "无法判断",
        "kind": suggestion.get("kind") or "未知",
        "risk": suggestion.get("risk") or "未知",
        "recommended_action": suggestion.get("recommended_action") or "none",
        "action_reason": suggestion.get("action_reason") or "",
        "summary": suggestion.get("summary") or "",
        "monitoring": suggestion.get("monitoring") or "",
        "pesticides": [
            {
                "name": p.get("name"),
                "cas_no": p.get("cas_no"),
                "safe_interval_days": p.get("safe_interval_days"),
            }
            for p in (suggestion.get("pesticides") or [])
        ],
        "warnings": list(suggestion.get("warnings") or []),
        "low_confidence": bool(suggestion.get("low_confidence")),
    }


def get_recognition(conn, recognition_id: int, days_to_harvest: int | None = None) -> dict | None:
    """读取一条识别记录；老种子数据的 suggestion_json 为空时用规则库重建。"""
    row = conn.execute("SELECT * FROM recognitions WHERE id=?", (recognition_id,)).fetchone()
    if not row:
        return None
    raw = dict(row)
    if raw.get("plot_id") is None:
        if not access.is_admin():
            return None
    elif not access.can_access_plot(conn, raw["plot_id"]):
        return None
    suggestion: dict = {}
    try:
        parsed = json.loads(raw.get("suggestion_json") or "{}")
        if isinstance(parsed, dict):
            suggestion = parsed
    except (TypeError, ValueError):
        suggestion = {}
    if not suggestion.get("pest_class"):
        suggestion = build_suggestion(
            raw.get("detected_class") or "无法判断",
            float(raw.get("confidence") or 0.0),
            days_to_harvest,
        )
    return {
        "id": raw["id"],
        "plot_id": raw.get("plot_id"),
        "detected_class": raw.get("detected_class") or "无法判断",
        "actual_class": raw.get("actual_class"),
        "confidence": float(raw.get("confidence") or 0.0),
        "status": raw.get("status") or "pending",
        "is_mock": bool(raw.get("is_mock")),
        "created_at": raw.get("created_at"),
        "suggestion": _compact_suggestion(suggestion),
    }


def list_recent_recognitions(conn, plot_id: int | None = None, limit: int = 5) -> list[dict]:
    sql = "SELECT * FROM recognitions "
    conditions: list[str] = []
    args: list = []
    if plot_id:
        conditions.append("plot_id=?")
        args.append(plot_id)
    scope, scope_args = access.child_scope("plot_id")
    if scope != "1=1":
        conditions.append(scope)
        args.extend(scope_args)
    if conditions:
        sql += "WHERE " + " AND ".join(conditions) + " "
    sql += "ORDER BY created_at DESC, id DESC LIMIT ?"
    args.append(max(1, min(int(limit), 20)))
    rows = conn.execute(sql, tuple(args)).fetchall()
    return [
        {
            "id": r["id"],
            "plot_id": r["plot_id"],
            "detected_class": r["detected_class"] or "无法判断",
            "actual_class": r["actual_class"],
            "confidence": float(r["confidence"] or 0.0),
            "status": r["status"] or "pending",
            "created_at": r["created_at"],
        }
        for r in rows
    ]
