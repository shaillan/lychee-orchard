"""地块与农事记录的数据访问。"""
from __future__ import annotations

import json
from datetime import datetime

from ..db import rows_to_dicts


def list_plots(conn) -> list[dict]:
    return rows_to_dicts(conn.execute("SELECT * FROM plots ORDER BY code").fetchall())


def get_plot(conn, plot_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM plots WHERE id=?", (plot_id,)).fetchone()
    return dict(row) if row else None


def operations_for_plot(conn, plot_id: int, limit: int = 30) -> list[dict]:
    return rows_to_dicts(conn.execute(
        "SELECT * FROM farm_operations WHERE plot_id=? ORDER BY operation_date DESC LIMIT ?",
        (plot_id, limit),
    ).fetchall())


def pesticides_for_plot(conn, plot_id: int, limit: int = 20) -> list[dict]:
    return rows_to_dicts(conn.execute(
        "SELECT * FROM pesticide_records WHERE plot_id=? ORDER BY apply_time DESC LIMIT ?",
        (plot_id, limit),
    ).fetchall())


def yields_for_plot(conn, plot_id: int) -> list[dict]:
    return rows_to_dicts(conn.execute(
        "SELECT * FROM yield_records WHERE plot_id=? ORDER BY season", (plot_id,)
    ).fetchall())


def insert_plot(conn, payload) -> int:
    cur = conn.execute(
        "INSERT INTO plots(code, name, variety, area_mu, tree_count, planting_year, location, created_at) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (payload.code, payload.name, payload.variety, payload.area_mu, payload.tree_count,
         payload.planting_year, payload.location, datetime.now().isoformat(timespec="seconds")),
    )
    return int(cur.lastrowid)


def insert_operation(conn, *, plot_id: int, operation_type: str, operator: str,
                     operation_date: str, detail: dict, images: list,
                     created_at: str | None = None) -> int:
    cur = conn.execute(
        "INSERT INTO farm_operations(plot_id, operation_type, operator, operation_date, detail, images, created_at) "
        "VALUES (?,?,?,?,?,?,?)",
        (plot_id, operation_type, operator, operation_date,
         json.dumps(detail, ensure_ascii=False), json.dumps(images),
         created_at or datetime.now().isoformat(timespec="seconds")),
    )
    return int(cur.lastrowid)


def list_operations(conn, plot_id: int | None = None, limit: int = 50,
                    before_id: int | None = None) -> list[dict]:
    sql = ("SELECT o.*, p.name AS plot_name FROM farm_operations o "
           "JOIN plots p ON p.id=o.plot_id ")
    conditions: list[str] = []
    args: list = []
    if plot_id:
        conditions.append("o.plot_id=?")
        args.append(plot_id)
    if before_id:
        conditions.append("o.id<?")
        args.append(before_id)
    if conditions:
        sql += "WHERE " + " AND ".join(conditions) + " "
    sql += "ORDER BY o.id DESC LIMIT ?"
    args.append(limit)
    return rows_to_dicts(conn.execute(sql, tuple(args)).fetchall())
