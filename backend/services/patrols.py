"""巡园报告服务：按 patrol_id 聚合识别记录。"""
from __future__ import annotations

from .. import patrol
from ..db import get_conn, rows_to_dicts


class PatrolNotFoundError(LookupError):
    pass


def get_patrol_report(patrol_id: str) -> dict:
    with get_conn() as conn:
        rows = rows_to_dicts(conn.execute(
            "SELECT * FROM recognitions WHERE patrol_id=? ORDER BY id", (patrol_id,),
        ).fetchall())
        if not rows:
            raise PatrolNotFoundError("该次巡园没有识别记录")
        plot_names = {
            r["id"]: r["name"]
            for r in conn.execute("SELECT id, name FROM plots").fetchall()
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
