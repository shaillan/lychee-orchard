"""用药合规明细：最早可采日 + 剩余天数 + 状态。"""
from __future__ import annotations

from datetime import date, timedelta

from .. import access
from ..db import get_conn, rows_to_dicts
from .safety import parse_date


def compliance_row(rec: dict, as_of: date | None = None) -> dict:
    try:
        earliest = parse_date(rec["apply_time"]) + timedelta(days=int(rec["safe_interval_days"] or 0))
        remaining = (earliest - (as_of or date.today())).days
    except (ValueError, TypeError):
        return {
            **rec,
            "earliest_harvest_date": "",
            "days_remaining": None,
            "safe": False,
            "status": "unknown",
            "compliance_label": "日期异常",
        }
    return {
        **rec,
        "earliest_harvest_date": earliest.isoformat(),
        "days_remaining": max(remaining, 0),
        "safe": remaining <= 0,
        "status": "ok" if remaining <= 0 else "waiting",
        "compliance_label": "已过安全间隔期" if remaining <= 0 else f"还需 {remaining} 天",
    }


def compliance_rows(plot_id: int | None = None, limit: int = 200) -> list[dict]:
    with get_conn() as conn:
        sql = ("SELECT r.*, p.name AS plot_name FROM pesticide_records r "
               "JOIN plots p ON p.id=r.plot_id WHERE r.voided_at IS NULL ")
        args: tuple = ()
        if plot_id:
            sql += "AND r.plot_id=? "
            args = (plot_id,)
        owner_condition, owner_args = access.plot_scope("p")
        if owner_condition != "1=1":
            sql += f"AND {owner_condition} "
            args = (*args, *owner_args)
        sql += "ORDER BY r.apply_time DESC, r.id DESC LIMIT ?"
        rows = rows_to_dicts(conn.execute(sql, (*args, limit)).fetchall())
    today = date.today()
    return [compliance_row(r, today) for r in rows]
