"""今日待办聚合服务。"""
from __future__ import annotations

from datetime import date, datetime, timedelta

from .. import crack, maturity, weather
from ..db import get_conn
from ..repositories import todos as repo
from .batches import cold_chain_for
from .plots import maturity_for
from .safety import check_safety


def today() -> str:
    return date.today().isoformat()


def build_todos() -> list[dict]:
    with get_conn() as conn:
        plots = repo.list_plots(conn)
        items: list[dict] = []
        for p in plots:
            safety = check_safety(conn, p["id"], today())
            if not safety["safe"]:
                items.append({
                    "level": "critical",
                    "type": "safety",
                    "plot_id": p["id"],
                    "title": f"{p['name']} 处于用药安全间隔期",
                    "detail": safety["message"],
                    "action": "查看用药台账",
                })
            last_date = repo.last_operation_date(conn, p["id"])
            if last_date:
                gap = (date.today() - date.fromisoformat(last_date)).days
                if gap >= 10:
                    items.append({
                        "level": "warning",
                        "type": "operation",
                        "plot_id": p["id"],
                        "title": f"{p['name']} 已 {gap} 天未记录农事",
                        "detail": "建议安排一次巡园并补录农事记录",
                        "action": "去填报",
                    })
            pending = repo.blocked_batch_count(conn, p["id"])
            if pending:
                items.append({
                    "level": "serious",
                    "type": "batch",
                    "plot_id": p["id"],
                    "title": f"{p['name']} 有 {pending} 个批次被拦截",
                    "detail": "安全间隔期未满，暂不能生成销售溯源码",
                    "action": "查看批次",
                })

            window = maturity_for(p)
            if window["status"] == "临近":
                items.append({
                    "level": "warning",
                    "type": "harvest",
                    "plot_id": p["id"],
                    "variety": p["variety"],
                    "title": f"{p['name']} {p['variety']} {window['days_to_start']} 天后进入最佳采收期",
                    "detail": window["label"],
                    "action": "查看采收窗口",
                })
            elif window["status"] == "最佳":
                items.append({
                    "level": "warning",
                    "type": "harvest",
                    "plot_id": p["id"],
                    "variety": p["variety"],
                    "title": f"{p['name']} {p['variety']} 正处于最佳采收期（剩余 {window['days_remaining']} 天）",
                    "detail": window["label"],
                    "action": "查看采收窗口",
                })
            elif window["status"] == "已过" and window["days_overdue"] <= maturity.STALE_DAYS:
                items.append({
                    "level": "serious",
                    "type": "harvest",
                    "plot_id": p["id"],
                    "variety": p["variety"],
                    "title": f"{p['name']} {p['variety']} 已过最佳采收期 {window['days_overdue']} 天",
                    "detail": "建议尽快采收或转入加工，避免果品品质下降",
                    "action": "查看采收窗口",
                })

        recent = repo.recent_pending_recognitions(
            conn,
            (datetime.now() - timedelta(days=7)).isoformat(timespec="seconds"),
        )
        for r in recent:
            items.append({
                "level": "serious" if r["c"] >= 5 else "warning",
                "type": "recognition",
                "pest_class": r["detected_class"],
                "count": r["c"],
                "title": f"近 7 天「{r['detected_class']}」未处置识别 {r['c']} 次",
                "detail": "病虫害有集中发生趋势，请前往识别记录处置",
                "action": "去处置",
            })

        try:
            risk = weather.get_pest_risk()
        except Exception:
            risk = None
        if risk:
            items.append({
                "level": "serious" if risk["level"] == "high" else "warning",
                "type": "weather",
                "pest_class": risk["pest"],
                "title": f"天气预警：未来利于「{risk['pest']}」发生",
                "detail": risk["detail"],
                "action": "雨前预防",
            })

        for b in repo.released_batches(conn):
            chain = cold_chain_for(b)
            hours = chain.get("hours_since_harvest")
            if hours is None:
                continue
            if chain["status"] == "overdue":
                items.append({
                    "level": "critical",
                    "type": "coldchain",
                    "plot_id": b["plot_id"],
                    "batch_no": b["batch_no"],
                    "hours_since_harvest": hours,
                    "title": f"{b['batch_no']} 离树 {hours:.0f} 小时仍未预冷",
                    "detail": chain["message"],
                    "action": "记录预冷",
                })
            if 24 <= hours <= 24 * 7 and not repo.residue_count(conn, b["id"]):
                items.append({
                    "level": "warning",
                    "type": "residue",
                    "plot_id": b["plot_id"],
                    "batch_no": b["batch_no"],
                    "title": f"{b['batch_no']} 尚无农残快检记录",
                    "detail": "离树已超过 24 小时，建议尽快送检或录入检测结果",
                    "action": "录入检测",
                })

        try:
            days = weather.get_extended_days(non_blocking=True)
        except Exception:
            days = None
        if days:
            crack_items = []
            for p in plots:
                found = crack.evaluate_crack_risk(
                    days, p.get("variety") or "",
                    phenology=maturity.phenology(p.get("variety") or ""))
                if not found:
                    continue
                crack_items.append({
                    "level": "serious" if found["level"] == "high" else "warning",
                    "type": "crack",
                    "plot_id": p["id"],
                    "variety": p["variety"],
                    "title": f"{p['name']} {p['variety']} 裂果风险高",
                    "detail": found["detail"],
                    "action": "查看地块",
                })
            items.extend(crack_items[:2])

        if not items:
            items.append({"level": "good", "title": "今日暂无待办", "detail": "果园状态正常", "action": ""})
        return items
