"""轻量审计日志：写当前租户数据库，失败不影响主流程。"""
from __future__ import annotations

import logging
from datetime import datetime

from ..db import get_conn

logger = logging.getLogger(__name__)


def write(action: str, *, actor: str = "", target: str = "",
          detail: str = "", conn=None) -> None:
    try:
        sql = ("INSERT INTO audit_log(actor, action, target, detail, created_at) "
               "VALUES (?,?,?,?,?)")
        args = (actor, action, target, detail,
                datetime.now().isoformat(timespec="seconds"))
        if conn is not None:
            conn.execute(sql, args)
            return
        with get_conn() as own:
            own.execute(sql, args)
    except Exception:
        logger.warning("审计日志写入失败：%s", action, exc_info=True)


def recent(limit: int = 100) -> list[dict]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (max(1, min(limit, 500)),),
        ).fetchall()
    return [dict(row) for row in rows]
