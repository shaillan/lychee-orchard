"""Idempotency-Key：同一租户内重复 POST 返回第一次的结果。"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime

from .db import get_conn


class IdempotencyConflict(RuntimeError):
    """同一个 Key 被用于不同请求内容。"""


def request_hash(*parts) -> str:
    raw = json.dumps(parts, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def get(key: str, method: str, path: str, fingerprint: str) -> dict | None:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT request_hash, response_json FROM idempotency_keys "
            "WHERE key=? AND method=? AND path=?",
            (key, method, path),
        ).fetchone()
    if not row:
        return None
    if row["request_hash"] != fingerprint:
        raise IdempotencyConflict("同一个 Idempotency-Key 不能用于不同的请求内容")
    return json.loads(row["response_json"])


def save(key: str, method: str, path: str, fingerprint: str, response: dict) -> None:
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO idempotency_keys("
            "key, method, path, request_hash, status_code, response_json, created_at"
            ") VALUES (?,?,?,?,?,?,?) "
            "ON CONFLICT(key, method, path) DO UPDATE SET "
            "request_hash=excluded.request_hash, status_code=excluded.status_code, "
            "response_json=excluded.response_json, created_at=excluded.created_at",
            (
                key, method, path, fingerprint, 200,
                json.dumps(response, ensure_ascii=False),
                datetime.now().isoformat(timespec="seconds"),
            ),
        )
