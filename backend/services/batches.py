"""批次、冷链、农残与溯源服务。"""
from __future__ import annotations

import json
from datetime import date, datetime

from fastapi import HTTPException

from .. import access
from ..db import get_conn, tenant_db_exists
from ..repositories import batches as repo
from ..traceability import append_hash, make_batch_no, verify_chain
from .compliance import compliance_row
from .plots import plot_or_404
from .safety import SafetyDateError, check_safety, parse_date


def today() -> str:
    return date.today().isoformat()


def parse_dt(value: str) -> datetime:
    text = str(value or "").strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    raise HTTPException(400, f"时间格式应为 YYYY-MM-DD 或 YYYY-MM-DD HH:MM:SS：{value}")


def cold_chain_for(batch: dict, now: datetime | None = None) -> dict:
    now = now or datetime.now()
    estimated = not batch.get("harvest_at")
    try:
        harvest_at = parse_dt(batch["harvest_at"]) if batch.get("harvest_at") \
            else parse_dt(f"{batch['harvest_date']} 06:00:00")
    except (HTTPException, KeyError):
        return {
            "harvest_at": None, "harvest_at_estimated": True,
            "precooled_at": None, "shipped_at": None, "arrived_at": None,
            "hours_since_harvest": None, "precool_hours": None,
            "stage": "harvested", "status": "legacy", "message": "采收时间缺失",
        }

    age_hours = (now - harvest_at).total_seconds() / 3600
    precooled_at, shipped_at, arrived_at = batch.get("precooled_at"), batch.get("shipped_at"), batch.get("arrived_at")
    precool_hours = None
    if precooled_at:
        try:
            precool_hours = round((parse_dt(precooled_at) - harvest_at).total_seconds() / 3600, 1)
        except HTTPException:
            precool_hours = None

    if arrived_at:
        stage, status = "arrived", "arrived"
    elif shipped_at:
        stage, status = "shipped", "transit"
    elif precooled_at:
        stage, status = "precooled", "cooling"
    else:
        stage = "harvested"
        if estimated and age_hours > 24 * 7:
            status = "legacy"
        else:
            status = "overdue" if age_hours > 24 else "pending"

    if status == "overdue":
        message = f"离树 {age_hours:.0f} 小时仍未预冷，品质开始下降"
    elif status == "pending":
        message = f"离树 {age_hours:.0f} 小时，建议 24 小时内完成预冷"
    elif status == "cooling":
        message = f"已预冷（离树 {precool_hours if precool_hours is not None else '—'} 小时），待装车"
    elif status == "transit":
        message = "冷链运输中"
    elif status == "arrived":
        message = "已到货"
    else:
        message = "历史批次，无采后记录"

    return {
        "harvest_at": harvest_at.strftime("%Y-%m-%d %H:%M:%S"),
        "harvest_at_estimated": estimated,
        "precooled_at": precooled_at,
        "shipped_at": shipped_at,
        "arrived_at": arrived_at,
        "hours_since_harvest": round(age_hours, 1) if age_hours >= 0 else 0.0,
        "precool_hours": precool_hours,
        "stage": stage,
        "status": status,
        "message": message,
    }


def residue_rows(conn, batch_id: int) -> list[dict]:
    rows = repo.list_residues(conn, batch_id)
    for row in rows:
        try:
            row["items"] = json.loads(row.pop("items_json") or "[]")
        except (TypeError, ValueError):
            row["items"] = []
    return rows


def residue_conclusion(rows: list[dict]) -> str:
    """最新一条结论优先；没有记录时为「待检测」。"""
    return rows[0]["conclusion"] if rows else "待检测"


def batch_or_404(conn, batch_no: str) -> dict:
    batch = repo.get_by_batch_no(conn, batch_no)
    if not batch or not access.can_access_plot(conn, batch["plot_id"]):
        raise HTTPException(404, "批次不存在")
    return batch


def create_batch(payload) -> dict:
    with get_conn() as conn:
        plot = plot_or_404(conn, payload.plot_id)
        try:
            parse_date(payload.harvest_date)
        except SafetyDateError as exc:
            raise HTTPException(400, str(exc))
        safety = check_safety(conn, payload.plot_id, payload.harvest_date)
        batch_no = make_batch_no(plot["code"], payload.harvest_date, payload.packaging_seq)
        status = "released" if safety["safe"] else "blocked"
        block_reason = None if safety["safe"] else safety["message"]
        harvest_at = payload.harvest_at
        if harvest_at:
            parse_dt(harvest_at)
        try:
            batch_id = repo.insert_batch(
                conn,
                batch_no=batch_no,
                plot_id=payload.plot_id,
                variety=plot["variety"],
                harvest_date=payload.harvest_date,
                packaging_seq=payload.packaging_seq,
                status=status,
                block_reason=block_reason,
                harvest_at=harvest_at,
            )
        except Exception:
            raise HTTPException(400, "该地块当日该顺序号的批次已存在")
        if status == "released":
            append_hash(conn, batch_id,
                        {"batch_no": batch_no, "stage": "种植", "plot": plot["code"]},
                        "种植档案摘要")
            append_hash(conn, batch_id,
                        {"batch_no": batch_no, "stage": "管护", "safety": safety["message"]},
                        "管护记录摘要")
        row = repo.get_by_id(conn, batch_id) or {}
        return {
            "id": batch_id, "batch_no": batch_no, "trace_code": batch_no,
            "status": status, "block_reason": block_reason,
            "qrcode_url": f"/api/batches/{batch_no}/qrcode",
            "cold_chain": cold_chain_for(row),
            "residue_conclusion": "待检测",
        }


def list_batches() -> list[dict]:
    with get_conn() as conn:
        rows = repo.list_batches(conn)
        for r in rows:
            r["qrcode_url"] = f"/api/batches/{r['batch_no']}/qrcode"
            r["cold_chain"] = cold_chain_for(r)
            r["residue_tests"] = residue_rows(conn, r["id"])
            r["residue_conclusion"] = residue_conclusion(r["residue_tests"])
        return rows


def record_cold_chain(batch_no: str, payload) -> dict:
    event = (payload.event or "").strip().lower()
    column = {"precool": "precooled_at", "ship": "shipped_at", "arrive": "arrived_at"}.get(event)
    if not column:
        raise HTTPException(400, "event 取值应为 precool / ship / arrive")

    with get_conn() as conn:
        batch = batch_or_404(conn, batch_no)
        if batch["status"] != "released":
            raise HTTPException(400, "拦截批次不能登记冷链，请先处理拦截原因")

        at = parse_dt(payload.at) if payload.at else datetime.now()
        if at.date().isoformat() < batch["harvest_date"]:
            raise HTTPException(400, "冷链节点时间不能早于采收日期")

        chain = cold_chain_for(batch, now=at)
        harvest_at = parse_dt(chain["harvest_at"]) if chain.get("harvest_at") else None
        if harvest_at and at < harvest_at:
            raise HTTPException(400, "冷链节点时间不能早于离树时间")

        order = ["precooled_at", "shipped_at", "arrived_at"]
        index = order.index(column)
        if batch.get(column):
            raise HTTPException(409, "该冷链节点已登记")
        for earlier in order[:index]:
            if not batch.get(earlier):
                raise HTTPException(400, f"请先登记 {earlier.replace('_at', '')} 节点")

        stamp = at.strftime("%Y-%m-%d %H:%M:%S")
        label = {"precool": "预冷", "ship": "发运", "arrive": "到货"}[event]
        repo.update_batch(conn, batch["id"], **{column: stamp})
        batch[column] = stamp
        append_hash(conn, batch["id"],
                    {"batch_no": batch_no, "stage": "冷链", "event": event, "at": stamp},
                    f"冷链·{label}")
        return {"batch_no": batch_no, "event": event, "cold_chain": cold_chain_for(batch)}


def add_residue_test(batch_no: str, payload) -> dict:
    conclusion = (payload.conclusion or "").strip()
    if conclusion not in {"合格", "不合格", "待复检"}:
        raise HTTPException(400, "conclusion 取值应为 合格 / 不合格 / 待复检")
    tested_at = payload.tested_at or today()
    try:
        parse_date(tested_at)
    except SafetyDateError as exc:
        raise HTTPException(400, str(exc))

    with get_conn() as conn:
        batch = batch_or_404(conn, batch_no)
        items = [item.model_dump() for item in payload.items]
        test_id = repo.insert_residue(
            conn,
            batch_id=batch["id"],
            tested_at=tested_at,
            lab=payload.lab,
            conclusion=conclusion,
            items=items,
            report_url=payload.report_url,
            operator=payload.operator,
            note=payload.note,
        )
        detection = f"农残快检{conclusion}"
        if payload.lab:
            detection += f"（{payload.lab} · {tested_at}）"
        repo.update_batch(conn, batch["id"], detection_report=detection)

        blocked_now = conclusion == "不合格" and batch["status"] == "released"
        if blocked_now:
            repo.update_batch(
                conn, batch["id"], status="blocked",
                block_reason="农残检测不合格，禁止销售",
            )

        append_hash(conn, batch["id"],
                    {"batch_no": batch_no, "stage": "检测", "conclusion": conclusion,
                     "lab": payload.lab, "tested_at": tested_at},
                    f"农残快检·{conclusion}")

        row = repo.get_by_id(conn, batch["id"]) or {}
        return {
            "id": test_id,
            "batch_no": batch_no,
            "conclusion": conclusion,
            "detection_report": detection,
            "status": row.get("status"),
            "block_reason": row.get("block_reason"),
            "blocked": blocked_now,
        }


def list_residue_tests(batch_no: str) -> list[dict]:
    with get_conn() as conn:
        batch = batch_or_404(conn, batch_no)
        return residue_rows(conn, batch["id"])


def batch_trace_code(batch_no: str) -> str:
    with get_conn() as conn:
        batch = repo.get_by_batch_no(conn, batch_no)
        if not batch or not access.can_access_plot(conn, batch["plot_id"]):
            raise HTTPException(404, "批次不存在")
        return batch["trace_code"]


def get_trace(code: str) -> dict:
    # 公开溯源允许带 tenant 查询，但不能因为一个不存在的租户名就新建数据库文件。
    if not tenant_db_exists():
        raise HTTPException(404, "溯源码不存在")
    with get_conn() as conn:
        batch = repo.get_by_trace_code(conn, code)
        if not batch:
            raise HTTPException(404, "溯源码不存在")
        # 公开溯源按溯源码访问，不做用户级过滤；溯源码本身就是凭证。
        plot_row = conn.execute(
            "SELECT * FROM plots WHERE id=?", (batch["plot_id"],)).fetchone()
        if not plot_row:
            raise HTTPException(404, "溯源码不存在")
        plot = dict(plot_row)
        ops = repo.trace_operations(conn, batch["plot_id"], batch["harvest_date"])
        pesticide_count, last_p, pesticides = repo.trace_pesticides(
            conn, batch["plot_id"], batch["harvest_date"])
        pesticides = [compliance_row(p) for p in pesticides]
        hashes = repo.trace_hashes(conn, batch["id"])
        residues = residue_rows(conn, batch["id"])

        safety_state = "未知"
        if last_p:
            elapsed = (parse_date(batch["harvest_date"]) - parse_date(last_p["apply_time"])).days
            safety_state = ("已过安全间隔期" if elapsed >= last_p["safe_interval_days"]
                            else "未过安全间隔期")

        return {
            "code": code,
            "batch_no": batch["batch_no"],
            "status": batch["status"],
            "block_reason": batch["block_reason"],
            "variety": batch["variety"],
            "harvest_date": batch["harvest_date"],
            "planting": {
                "orchard": "东风荔枝果园",
                "plot_name": plot["name"],
                "location": plot["location"],
                "variety": plot["variety"],
                "planting_year": plot["planting_year"],
                "area_mu": plot["area_mu"],
            },
            "care": {
                "operations": ops,
                "pesticide_count": pesticide_count,
                "pesticides": pesticides,
                "last_pesticide": last_p,
                "safety_state": safety_state,
            },
            "sales": {
                "detection_report": batch["detection_report"],
                "packaging": batch["packaging_info"],
                "logistics": batch["logistics"],
                "cold_chain": cold_chain_for(batch),
                "residue_tests": residues,
                "residue_conclusion": residue_conclusion(residues),
            },
            "hash_chain": hashes,
            "chain_verify": verify_chain(conn, batch_id=batch["id"]),
        }


def trace_verify() -> dict:
    if not tenant_db_exists():
        return {"total": 0, "valid": True, "tampered": [], "broken": [], "legacy": []}
    with get_conn() as conn:
        return verify_chain(conn)
