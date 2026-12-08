"""用药台账的数据访问。"""
from __future__ import annotations

from datetime import datetime

from .. import access
from ..db import rows_to_dicts


def list_records(conn, plot_id: int | None = None, limit: int = 100,
                 before_id: int | None = None) -> list[dict]:
    sql = ("SELECT r.*, p.name AS plot_name FROM pesticide_records r "
           "JOIN plots p ON p.id=r.plot_id ")
    conditions: list[str] = []
    args: list = []
    if plot_id:
        conditions.append("r.plot_id=?")
        args.append(plot_id)
    if before_id:
        conditions.append("r.id<?")
        args.append(before_id)
    owner_condition, owner_args = access.plot_scope("p")
    if owner_condition != "1=1":
        conditions.append(owner_condition)
        args.extend(owner_args)
    if conditions:
        sql += "WHERE " + " AND ".join(conditions) + " "
    sql += "ORDER BY r.id DESC LIMIT ?"
    args.append(limit)
    return rows_to_dicts(conn.execute(sql, tuple(args)).fetchall())


def insert_record(conn, *, plot_id: int, known: dict, dosage: str, dilution: str,
                  application_method: str, operator: str, apply_time: str,
                  safe_days: int, days_to_harvest: int | None) -> int:
    cur = conn.execute(
        "INSERT INTO pesticide_records(plot_id, pesticide_name, cas_no, dosage, dilution, "
        "application_method, operator, apply_time, safe_interval_days, target_pest, "
        "days_to_harvest, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (plot_id, known["name"], known["cas_no"], dosage, dilution,
         application_method, operator, apply_time, safe_days,
         "、".join(known["targets"]), days_to_harvest,
         datetime.now().isoformat(timespec="seconds")),
    )
    return int(cur.lastrowid)


def get_record(conn, table: str, record_id: int) -> dict | None:
    row = conn.execute(f"SELECT * FROM {table} WHERE id=?", (record_id,)).fetchone()
    if not row:
        return None
    data = dict(row)
    if not access.can_access_plot(conn, data.get("plot_id")):
        return None
    return data


def void_record(conn, table: str, record_id: int, *, reason: str, operator: str,
                voided_at: str) -> None:
    conn.execute(
        f"UPDATE {table} SET voided_at=?, void_reason=?, voided_by=? WHERE id=?",
        (voided_at, reason, operator, record_id),
    )
