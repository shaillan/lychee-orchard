"""数据看板聚合服务。"""
from __future__ import annotations

from datetime import date, datetime, timedelta

from ..db import get_conn
from ..repositories import dashboard as repo
from ..rules import PESTICIDE_BY_NAME
from .batches import cold_chain_for
from .compliance import compliance_rows
from .plots import maturity_for
from .safety import check_safety


def today() -> str:
    return date.today().isoformat()


def summary() -> dict:
    with get_conn() as conn:
        counts = repo.plots_aggregate(conn)
        now = datetime.now()
        applications = repo.pesticide_applications_30d(
            conn, (now - timedelta(days=30)).strftime("%Y-%m-%d"))
        recognitions, handled = repo.recognitions_7d(
            conn, (now - timedelta(days=7)).isoformat(timespec="seconds"))
        labelled, false_positive, corrected = repo.recognition_labels(conn)
        blocked, released = repo.batch_counts(conn)

        unsafe_plots = []
        harvest_ready = []
        for p in repo.all_plots(conn):
            safety = check_safety(conn, p["id"], today())
            if not safety["safe"]:
                unsafe_plots.append({
                    "plot": p["name"], "message": safety["message"],
                    "remaining_days": safety["remaining_days"],
                })
            window = maturity_for(p)
            if window["status"] in ("临近", "最佳"):
                harvest_ready.append({
                    "plot": p["name"], "variety": p["variety"],
                    "status": window["status"], "label": window["label"],
                    "days_to_start": window["days_to_start"],
                    "days_remaining": window["days_remaining"],
                })

        coldchain_overdue = sum(
            1 for b in repo.released_batches(conn)
            if cold_chain_for(b)["status"] == "overdue"
        )
        residue_unqualified = sum(
            1 for row in repo.residue_latest(conn) if row["conclusion"] == "不合格"
        )
        yield_2026 = repo.yield_2026(conn)

        return {
            "plots": counts["c"], "area_mu": round(counts["a"] or 0, 1),
            "trees": counts["t"] or 0,
            "pesticide_applications_30d": applications,
            "recognitions_7d": recognitions,
            "recognition_handled_7d": handled,
            "recognition_disposal_rate": round(handled / recognitions, 4) if recognitions else 0.0,
            "recognition_labelled": labelled,
            "recognition_false_positive": false_positive,
            "recognition_corrected": corrected,
            "recognition_correction_rate": round(corrected / labelled, 4) if labelled else 0.0,
            "blocked_batches": blocked, "released_batches": released,
            "coldchain_overdue": coldchain_overdue,
            "residue_unqualified": residue_unqualified,
            "harvest_ready": harvest_ready,
            "yield_2026_kg": round(yield_2026, 0),
            "unsafe_plots": unsafe_plots,
        }


def compliance(plot_id: int | None = None, limit: int = 200) -> dict:
    rows = compliance_rows(plot_id, limit)
    return {"as_of": today(), "count": len(rows), "rows": rows}


def yield_trend() -> dict:
    with get_conn() as conn:
        rows = repo.yield_rows(conn)
    seasons = sorted({r["season"] for r in rows})
    series_map: dict[str, dict] = {}
    for r in rows:
        key = f"{r['name']}（{r['variety']}）"
        s = series_map.setdefault(key, {"name": key, "actual": [], "estimated": []})
        s["actual"].append(r["actual_yield"])
        s["estimated"].append(r["estimated_yield"])
    return {
        "seasons": [str(s) for s in seasons],
        "series": list(series_map.values()),
        "unit": "kg",
    }


def pesticide_trend() -> dict:
    with get_conn() as conn:
        rows = repo.pesticide_rows(conn)
    months: dict[str, dict[str, int]] = {}
    for r in rows:
        month = r["apply_time"][:7]
        cat = PESTICIDE_BY_NAME.get(r["pesticide_name"], {}).get("category", "其他")
        bucket = months.setdefault(month, {})
        bucket[cat] = bucket.get(cat, 0) + 1
    keys = sorted(months)
    cats = ["杀虫剂", "杀菌剂", "除草剂"]
    return {
        "months": keys,
        "categories": cats,
        "series": [{"name": c, "data": [months[m].get(c, 0) for m in keys]} for c in cats],
    }


def pest_trend(weeks: int = 12) -> dict:
    start = datetime.now() - timedelta(weeks=weeks)
    with get_conn() as conn:
        rows = repo.pest_trend_rows(conn, start.isoformat(timespec="seconds"))

    buckets: dict[str, dict[str, int]] = {}
    for r in rows:
        dt = datetime.fromisoformat(r["created_at"])
        monday = dt - timedelta(days=dt.weekday())
        key = monday.strftime("%m-%d")
        buckets.setdefault(key, {})
        buckets[key][r["detected_class"]] = buckets[key].get(r["detected_class"], 0) + 1

    keys = sorted(buckets)
    totals: dict[str, int] = {}
    for b in buckets.values():
        for k, v in b.items():
            totals[k] = totals.get(k, 0) + v
    top = [k for k, _ in sorted(totals.items(), key=lambda x: -x[1])
           if k not in ("健康叶片", "健康果实")][:4]
    series = [{"name": k, "data": [buckets[m].get(k, 0) for m in keys]} for k in top]
    return {"weeks": keys, "series": series}


def pest_heatmap() -> dict:
    start = (datetime.now() - timedelta(days=90)).isoformat(timespec="seconds")
    with get_conn() as conn:
        rows = repo.heatmap_rows(conn, start)
        plots = repo.plot_names(conn)

    totals: dict[str, int] = {}
    for r in rows:
        totals[r["detected_class"]] = totals.get(r["detected_class"], 0) + r["c"]
    pests = [k for k, _ in sorted(totals.items(), key=lambda x: -x[1])][:6]
    lookup = {(r["plot_name"], r["detected_class"]): r["c"] for r in rows}
    data = [[i, j, lookup.get((plot, pest), 0)]
            for j, pest in enumerate(pests) for i, plot in enumerate(plots)]
    return {"plots": plots, "pests": pests, "data": data}
