"""今日待办所需的数据访问。"""
from __future__ import annotations

from .. import access
from ..db import rows_to_dicts


def list_plots(conn) -> list[dict]:
    condition, args = access.plot_scope("p")
    return rows_to_dicts(conn.execute(
        f"SELECT * FROM plots p WHERE {condition} ORDER BY code", tuple(args)
    ).fetchall())


def last_operation_date(conn, plot_id: int) -> str | None:
    scope, scope_args = access.child_scope("plot_id")
    row = conn.execute(
        f"SELECT operation_date FROM farm_operations WHERE plot_id=? AND voided_at IS NULL "
        f"AND {scope} ORDER BY operation_date DESC LIMIT 1", (plot_id, *scope_args),
    ).fetchone()
    return row["operation_date"] if row else None


def blocked_batch_count(conn, plot_id: int) -> int:
    scope, scope_args = access.child_scope("plot_id")
    return int(conn.execute(
        f"SELECT COUNT(*) AS c FROM batches WHERE plot_id=? AND status='blocked' AND {scope}",
        (plot_id, *scope_args),
    ).fetchone()["c"])


def recent_pending_recognitions(conn, since: str, limit: int = 2) -> list[dict]:
    scope, scope_args = access.child_scope("plot_id")
    return rows_to_dicts(conn.execute(
        f"SELECT detected_class, COUNT(*) AS c FROM recognitions "
        f"WHERE created_at >= ? AND detected_class NOT IN ('健康叶片','健康果实') "
        f"AND status='pending' AND {scope} GROUP BY detected_class ORDER BY c DESC LIMIT ?",
        (since, *scope_args, limit),
    ).fetchall())


def released_batches(conn) -> list[dict]:
    scope, scope_args = access.plot_scope("p")
    return rows_to_dicts(conn.execute(
        f"SELECT b.*, p.name AS plot_name FROM batches b JOIN plots p ON p.id=b.plot_id "
        f"WHERE b.status='released' AND {scope} ORDER BY b.harvest_date DESC",
        tuple(scope_args),
    ).fetchall())


def residue_count(conn, batch_id: int) -> int:
    return int(conn.execute(
        "SELECT COUNT(*) c FROM residue_tests WHERE batch_id=?", (batch_id,)
    ).fetchone()["c"])
