"""识别记录的数据访问。"""
from __future__ import annotations

import json
from datetime import datetime


def insert_recognition(
    conn,
    *,
    plot_id: int | None,
    user_id: str,
    image_url: str,
    result: dict,
    patrol_id: str | None,
) -> int:
    """写入一条识别结果，返回记录 id。"""
    suggestion = result.get("suggestion") or {}
    cur = conn.execute(
        "INSERT INTO recognitions(plot_id, user_id, image_url, detected_class, confidence, bbox, "
        "suggestion_text, suggestion_json, is_mock, patrol_id, created_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (
            plot_id,
            user_id,
            image_url,
            result.get("pest_class") or "无法判断",
            float(result.get("confidence") or 0.0),
            json.dumps(result.get("bbox") or []),
            suggestion.get("text") or "",
            json.dumps(suggestion, ensure_ascii=False),
            int(bool(result.get("is_mock"))),
            patrol_id,
            datetime.now().isoformat(timespec="seconds"),
        ),
    )
    return int(cur.lastrowid)
