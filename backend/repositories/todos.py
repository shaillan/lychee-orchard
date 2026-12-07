"""今日待办所需的数据访问。"""
from __future__ import annotations

from ..db import rows_to_dicts


def list_plots(conn) -> list[dict]:
    return rows_to_dicts(conn.execute("SELECT * FROM plots ORDER BY code").fetchall())


def last_operation_date(conn, plot_id: int) -> str | None:
    row = conn.execute(
        "SELECT operation_date FROM farm_operations WHERE plot_id=? AND voided_at IS NULL "
        "ORDER BY operation_date DESC LIMIT 1", (plot_id,),
    ).fetchone()
    return row["operation_date"] if row else None


def blocked_batch_count(conn, plot_id: int) -> int:
    return int(conn.execute(
        "SELECT COUNT(*) AS c FROM batches WHERE plot_id=? AND status='blocked'", (plot_id,)
    ).fetchone()["c"])


def recent_pending_recognitions(conn, since: str, limit: int = 2) -> list[dict]:
    return rows_to_dicts(conn.execute(
        "SELECT detected_class, COUNT(*) AS c FROM recognitions "
        "WHERE created_at >= ? AND detected_class NOT IN ('健康叶片','健康果实') "
        "AND status='pending' GROUP BY detected_class ORDER BY c DESC LIMIT ?",
        (since, limit),
    ).fetchall())


def released_batches(conn) -> list[dict]:
    return rows_to_dicts(conn.execute(
        "SELECT b.*, p.name AS plot_name FROM batches b JOIN plots p ON p.id=b.plot_id "
        "WHERE b.status='released' ORDER BY b.harvest_date DESC",
    ).fetchall())


def residue_count(conn, batch_id: int) -> int:
    return int(conn.execute(
        "SELECT COUNT(*) c FROM residue_tests WHERE batch_id=?", (batch_id,)
    ).fetchone()["c"])
