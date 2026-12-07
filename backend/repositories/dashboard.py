"""数据看板的查询。"""
from __future__ import annotations

from ..db import rows_to_dicts


def plots_aggregate(conn) -> dict:
    return dict(conn.execute(
        "SELECT COUNT(*) c, SUM(area_mu) a, SUM(tree_count) t FROM plots"
    ).fetchone())


def pesticide_applications_30d(conn, since: str) -> int:
    return int(conn.execute(
        "SELECT COUNT(*) c FROM pesticide_records WHERE apply_time >= ? AND voided_at IS NULL",
        (since,),
    ).fetchone()["c"])


def recognitions_7d(conn, since: str) -> tuple[int, int]:
    total = int(conn.execute(
        "SELECT COUNT(*) c FROM recognitions WHERE created_at >= ?", (since,)
    ).fetchone()["c"])
    handled = int(conn.execute(
        "SELECT COUNT(*) c FROM recognitions WHERE created_at >= ? AND status != 'pending'",
        (since,),
    ).fetchone()["c"])
    return total, handled


def recognition_labels(conn) -> tuple[int, int, int]:
    labelled = int(conn.execute(
        "SELECT COUNT(*) c FROM recognitions WHERE status != 'pending'"
    ).fetchone()["c"])
    false_positive = int(conn.execute(
        "SELECT COUNT(*) c FROM recognitions WHERE status='false_positive'"
    ).fetchone()["c"])
    corrected = int(conn.execute(
        "SELECT COUNT(*) c FROM recognitions WHERE actual_class IS NOT NULL "
        "AND actual_class != detected_class"
    ).fetchone()["c"])
    return labelled, false_positive, corrected


def batch_counts(conn) -> tuple[int, int]:
    blocked = int(conn.execute(
        "SELECT COUNT(*) c FROM batches WHERE status='blocked'"
    ).fetchone()["c"])
    released = int(conn.execute(
        "SELECT COUNT(*) c FROM batches WHERE status='released'"
    ).fetchone()["c"])
    return blocked, released


def all_plots(conn) -> list[dict]:
    return rows_to_dicts(conn.execute("SELECT * FROM plots").fetchall())


def released_batches(conn) -> list[dict]:
    return rows_to_dicts(conn.execute(
        "SELECT * FROM batches WHERE status='released'"
    ).fetchall())


def residue_latest(conn) -> list[dict]:
    return rows_to_dicts(conn.execute(
        "SELECT t.batch_id, t.conclusion FROM residue_tests t "
        "JOIN batches b ON b.id=t.batch_id "
        "WHERE t.id IN (SELECT MAX(id) FROM residue_tests GROUP BY batch_id)"
    ).fetchall())


def yield_2026(conn) -> float:
    return float(conn.execute(
        "SELECT SUM(actual_yield) y FROM yield_records WHERE season=2026"
    ).fetchone()["y"] or 0)


def yield_rows(conn) -> list[dict]:
    return rows_to_dicts(conn.execute(
        "SELECT p.name, p.variety, y.season, y.actual_yield, y.estimated_yield "
        "FROM yield_records y JOIN plots p ON p.id=y.plot_id ORDER BY y.season, p.id"
    ).fetchall())


def pesticide_rows(conn) -> list[dict]:
    return rows_to_dicts(conn.execute(
        "SELECT apply_time, pesticide_name FROM pesticide_records "
        "WHERE voided_at IS NULL ORDER BY apply_time"
    ).fetchall())


def pest_trend_rows(conn, since: str) -> list[dict]:
    return rows_to_dicts(conn.execute(
        "SELECT detected_class, created_at FROM recognitions WHERE created_at >= ?",
        (since,),
    ).fetchall())


def heatmap_rows(conn, since: str) -> list[dict]:
    return rows_to_dicts(conn.execute(
        "SELECT p.name AS plot_name, r.detected_class, COUNT(*) AS c "
        "FROM recognitions r JOIN plots p ON p.id=r.plot_id "
        "WHERE r.created_at >= ? AND r.detected_class NOT IN ('健康叶片','健康果实') "
        "GROUP BY p.name, r.detected_class", (since,),
    ).fetchall())


def plot_names(conn) -> list[str]:
    return [r["name"] for r in conn.execute("SELECT name FROM plots ORDER BY id").fetchall()]
