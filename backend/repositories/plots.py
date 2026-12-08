"""地块与农事记录的数据访问。"""
from __future__ import annotations

import json
from datetime import datetime

from .. import access
from ..db import rows_to_dicts


def list_plots(conn) -> list[dict]:
    condition, args = access.plot_scope("p")
    return rows_to_dicts(conn.execute(
        f"SELECT * FROM plots p WHERE {condition} ORDER BY code", tuple(args)
    ).fetchall())


def get_plot(conn, plot_id: int) -> dict | None:
    condition, args = access.plot_scope("p")
    row = conn.execute(
        f"SELECT * FROM plots p WHERE p.id=? AND {condition}", (plot_id, *args)
    ).fetchone()
    return dict(row) if row else None


def operations_for_plot(conn, plot_id: int, limit: int = 30) -> list[dict]:
    condition, args = access.child_scope("plot_id")
    return rows_to_dicts(conn.execute(
        f"SELECT * FROM farm_operations WHERE plot_id=? AND {condition} "
        "ORDER BY operation_date DESC LIMIT ?",
        (plot_id, *args, limit),
    ).fetchall())


def pesticides_for_plot(conn, plot_id: int, limit: int = 20) -> list[dict]:
    condition, args = access.child_scope("plot_id")
    return rows_to_dicts(conn.execute(
        f"SELECT * FROM pesticide_records WHERE plot_id=? AND {condition} "
        "ORDER BY apply_time DESC LIMIT ?",
        (plot_id, *args, limit),
    ).fetchall())


def yields_for_plot(conn, plot_id: int) -> list[dict]:
    condition, args = access.child_scope("plot_id")
    return rows_to_dicts(conn.execute(
        f"SELECT * FROM yield_records WHERE plot_id=? AND {condition} ORDER BY season",
        (plot_id, *args),
    ).fetchall())


def insert_plot(conn, payload, owner_id: int | None = None) -> int:
    cur = conn.execute(
        "INSERT INTO plots(code, name, variety, area_mu, tree_count, planting_year, location, owner_id, created_at) "
        "VALUES (?,?,?,?,?,?,?,?,?)",
        (payload.code, payload.name, payload.variety, payload.area_mu, payload.tree_count,
         payload.planting_year, payload.location, owner_id,
         datetime.now().isoformat(timespec="seconds")),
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
    owner_condition, owner_args = access.plot_scope("p")
    if owner_condition != "1=1":
        conditions.append(owner_condition)
        args.extend(owner_args)
    if conditions:
        sql += "WHERE " + " AND ".join(conditions) + " "
    sql += "ORDER BY o.id DESC LIMIT ?"
    args.append(limit)
    return rows_to_dicts(conn.execute(sql, tuple(args)).fetchall())


def list_all_plots(conn) -> list[dict]:
    return rows_to_dicts(conn.execute("SELECT * FROM plots ORDER BY code").fetchall())


def get_plot_raw(conn, plot_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM plots WHERE id=?", (plot_id,)).fetchone()
    return dict(row) if row else None


def list_assignments(conn, plot_id: int) -> list[dict]:
    return rows_to_dicts(conn.execute(
        "SELECT a.user_id, u.username, u.role, a.created_at "
        "FROM plot_assignments a JOIN users u ON u.id=a.user_id "
        "WHERE a.plot_id=? ORDER BY a.user_id", (plot_id,),
    ).fetchall())


def assign_plot(conn, plot_id: int, user_id: int, created_at: str) -> None:
    conn.execute(
        "INSERT INTO plot_assignments(plot_id, user_id, created_at) VALUES (?,?,?) "
        "ON CONFLICT(plot_id, user_id) DO NOTHING",
        (plot_id, user_id, created_at),
    )


def unassign_plot(conn, plot_id: int, user_id: int) -> None:
    conn.execute(
        "DELETE FROM plot_assignments WHERE plot_id=? AND user_id=?",
        (plot_id, user_id),
    )


def transfer_plot(conn, plot_id: int, user_id: int | None) -> None:
    conn.execute("UPDATE plots SET owner_id=? WHERE id=?", (user_id, plot_id))


def list_users(conn) -> list[dict]:
    return rows_to_dicts(conn.execute(
        "SELECT id, username, role, display_name, created_at FROM users ORDER BY id"
    ).fetchall())


def get_user(conn, user_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
    return dict(row) if row else None
