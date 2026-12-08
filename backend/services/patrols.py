"""巡园报告服务：按 patrol_id 聚合识别记录。"""
from __future__ import annotations

from .. import access, patrol
from ..db import get_conn, rows_to_dicts


class PatrolNotFoundError(LookupError):
    pass


def get_patrol_report(patrol_id: str) -> dict:
    with get_conn() as conn:
        scope, scope_args = access.child_scope("plot_id")
        rows = rows_to_dicts(conn.execute(
            f"SELECT * FROM recognitions WHERE patrol_id=? AND {scope} ORDER BY id",
            (patrol_id, *scope_args),
        ).fetchall())
        if not rows:
            raise PatrolNotFoundError("该次巡园没有识别记录")
        plot_scope, plot_args = access.plot_scope("p")
        plot_names = {
            r["id"]: r["name"]
            for r in conn.execute(
                f"SELECT p.id, p.name FROM plots p WHERE {plot_scope}", tuple(plot_args)
            ).fetchall()
        }
    report = patrol.build_patrol_report(rows, plot_names, patrol_id)
    report["items"] = [
        {
            "id": r["id"], "plot_id": r["plot_id"],
            "detected_class": r["detected_class"], "confidence": r["confidence"],
            "image_url": r["image_url"], "status": r["status"],
        }
        for r in rows
    ]
    return report
