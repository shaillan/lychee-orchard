"""数据看板的查询。"""
from __future__ import annotations

from .. import access
from ..db import rows_to_dicts


def plots_aggregate(conn) -> dict:
    condition, args = access.plot_scope("p")
    return dict(conn.execute(
        f"SELECT COUNT(*) c, SUM(area_mu) a, SUM(tree_count) t FROM plots p WHERE {condition}",
        tuple(args),
    ).fetchone())


def pesticide_applications_30d(conn, since: str) -> int:
    scope, scope_args = access.child_scope("plot_id")
    return int(conn.execute(
        f"SELECT COUNT(*) c FROM pesticide_records WHERE apply_time >= ? AND voided_at IS NULL "
        f"AND {scope}", (since, *scope_args),
    ).fetchone()["c"])


def recognitions_7d(conn, since: str) -> tuple[int, int]:
    scope, scope_args = access.child_scope("plot_id")
    total = int(conn.execute(
        f"SELECT COUNT(*) c FROM recognitions WHERE created_at >= ? AND {scope}",
        (since, *scope_args),
    ).fetchone()["c"])
    handled = int(conn.execute(
        f"SELECT COUNT(*) c FROM recognitions WHERE created_at >= ? AND status != 'pending' "
        f"AND {scope}", (since, *scope_args),
    ).fetchone()["c"])
    return total, handled


def recognition_labels(conn) -> tuple[int, int, int]:
    scope, scope_args = access.child_scope("plot_id")
    labelled = int(conn.execute(
        f"SELECT COUNT(*) c FROM recognitions WHERE status != 'pending' AND {scope}",
        tuple(scope_args),
    ).fetchone()["c"])
    false_positive = int(conn.execute(
        f"SELECT COUNT(*) c FROM recognitions WHERE status='false_positive' AND {scope}",
        tuple(scope_args),
    ).fetchone()["c"])
    corrected = int(conn.execute(
        f"SELECT COUNT(*) c FROM recognitions WHERE actual_class IS NOT NULL "
        f"AND actual_class != detected_class AND {scope}", tuple(scope_args),
    ).fetchone()["c"])
    return labelled, false_positive, corrected


def batch_counts(conn) -> tuple[int, int]:
    scope, scope_args = access.child_scope("plot_id")
    blocked = int(conn.execute(
        f"SELECT COUNT(*) c FROM batches WHERE status='blocked' AND {scope}",
        tuple(scope_args),
    ).fetchone()["c"])
    released = int(conn.execute(
        f"SELECT COUNT(*) c FROM batches WHERE status='released' AND {scope}",
        tuple(scope_args),
    ).fetchone()["c"])
    return blocked, released


def all_plots(conn) -> list[dict]:
    condition, args = access.plot_scope("p")
    return rows_to_dicts(conn.execute(
        f"SELECT * FROM plots p WHERE {condition}", tuple(args)).fetchall())


def released_batches(conn) -> list[dict]:
    scope, scope_args = access.child_scope("plot_id")
    return rows_to_dicts(conn.execute(
        f"SELECT * FROM batches WHERE status='released' AND {scope}", tuple(scope_args)
    ).fetchall())


def residue_latest(conn) -> list[dict]:
    scope, scope_args = access.child_scope("b.plot_id")
    return rows_to_dicts(conn.execute(
        f"SELECT t.batch_id, t.conclusion FROM residue_tests t "
        f"JOIN batches b ON b.id=t.batch_id "
        f"WHERE t.id IN (SELECT MAX(id) FROM residue_tests GROUP BY batch_id) AND {scope}",
        tuple(scope_args),
    ).fetchall())


def yield_2026(conn) -> float:
    scope, scope_args = access.child_scope("plot_id")
    return float(conn.execute(
        f"SELECT SUM(actual_yield) y FROM yield_records WHERE season=2026 AND {scope}",
        tuple(scope_args),
    ).fetchone()["y"] or 0)


def yield_rows(conn) -> list[dict]:
    condition, args = access.plot_scope("p")
    return rows_to_dicts(conn.execute(
        f"SELECT p.name, p.variety, y.season, y.actual_yield, y.estimated_yield "
        f"FROM yield_records y JOIN plots p ON p.id=y.plot_id WHERE {condition} "
        "ORDER BY y.season, p.id", tuple(args),
    ).fetchall())


def pesticide_rows(conn) -> list[dict]:
    scope, scope_args = access.child_scope("plot_id")
    return rows_to_dicts(conn.execute(
        f"SELECT apply_time, pesticide_name FROM pesticide_records "
        f"WHERE voided_at IS NULL AND {scope} ORDER BY apply_time", tuple(scope_args)
    ).fetchall())


def pest_trend_rows(conn, since: str) -> list[dict]:
    scope, scope_args = access.child_scope("plot_id")
    return rows_to_dicts(conn.execute(
        f"SELECT detected_class, created_at FROM recognitions WHERE created_at >= ? "
        f"AND {scope}", (since, *scope_args),
    ).fetchall())


def heatmap_rows(conn, since: str) -> list[dict]:
    condition, args = access.plot_scope("p")
    return rows_to_dicts(conn.execute(
        f"SELECT p.name AS plot_name, r.detected_class, COUNT(*) AS c "
        f"FROM recognitions r JOIN plots p ON p.id=r.plot_id "
        f"WHERE r.created_at >= ? AND r.detected_class NOT IN ('健康叶片','健康果实') "
        f"AND {condition} GROUP BY p.name, r.detected_class", (since, *args),
    ).fetchall())


def plot_names(conn) -> list[str]:
    condition, args = access.plot_scope("p")
    return [r["name"] for r in conn.execute(
        f"SELECT p.name FROM plots p WHERE {condition} ORDER BY p.id", tuple(args)
    ).fetchall()]
