"""游标分页小工具：响应体保持数组，下一页游标放在 X-Next-Cursor 头。"""
from __future__ import annotations


def next_cursor(rows: list[dict], limit: int, key: str = "id") -> str | None:
    if not rows or len(rows) < limit:
        return None
    value = rows[-1].get(key)
    return str(value) if value is not None else None
