"""用药台账服务。"""
from __future__ import annotations

from datetime import date, datetime, timedelta

from ..db import get_conn
from ..repositories import pesticides as repo
from ..rules import PESTICIDES
from .plots import plot_or_404
from .safety import check_safety, parse_date, resolve_pesticide


class RecordNotFoundError(LookupError):
    pass


class RecordAlreadyVoidedError(RuntimeError):
    pass


def list_pesticides() -> list[dict]:
    return PESTICIDES


def list_records(plot_id: int | None = None, limit: int = 100,
                 before_id: int | None = None) -> list[dict]:
    with get_conn() as conn:
        return repo.list_records(conn, plot_id, limit, before_id)


def write_pesticide(
    conn,
    *,
    plot_id: int,
    pesticide_name: str,
    cas_no: str | None = None,
    dosage: str = "",
    dilution: str = "",
    application_method: str = "叶面喷雾",
    operator: str = "果农",
    apply_time: str | None = None,
    days_to_harvest: int | None = None,
) -> dict:
    plot_or_404(conn, plot_id)
    known = resolve_pesticide(pesticide_name, cas_no)
    applied = apply_time or date.today().isoformat()
    safe_days = int(known["safe_interval_days"])
    record_id = repo.insert_record(
        conn,
        plot_id=plot_id,
        known=known,
        dosage=dosage or known["dosage_hint"],
        dilution=dilution,
        application_method=application_method,
        operator=operator,
        apply_time=applied,
        safe_days=safe_days,
        days_to_harvest=days_to_harvest,
    )
    harvest_after = (parse_date(applied) + timedelta(days=safe_days)).isoformat()
    return {
        "id": record_id,
        "pesticide_name": known["name"],
        "cas_no": known["cas_no"],
        "safe_interval_days": safe_days,
        "earliest_harvest_date": harvest_after,
        "warning": f"安全间隔期 {safe_days} 天，{harvest_after} 之后方可采收",
    }


def create_record(payload) -> dict:
    with get_conn() as conn:
        return write_pesticide(
            conn,
            plot_id=payload.plot_id,
            pesticide_name=payload.pesticide_name,
            cas_no=payload.cas_no,
            dosage=payload.dosage,
            dilution=payload.dilution,
            application_method=payload.application_method,
            operator=payload.operator,
            apply_time=payload.apply_time,
            days_to_harvest=payload.days_to_harvest,
        )


def void_record(table: str, record_id: int, payload) -> dict:
    with get_conn() as conn:
        row = repo.get_record(conn, table, record_id)
        if not row:
            raise RecordNotFoundError("记录不存在")
        if row["voided_at"]:
            raise RecordAlreadyVoidedError(
                f"该记录已于 {row['voided_at']} 作废，无需重复操作"
            )
        now = datetime.now().isoformat(timespec="seconds")
        reason = (payload.reason or "").strip() or "未填写原因"
        operator = payload.operator or "果农"
        repo.void_record(conn, table, record_id, reason=reason, operator=operator,
                         voided_at=now)
        return {
            **row,
            "voided_at": now,
            "void_reason": reason,
            "voided_by": operator,
        }


def safety_status(plot_id: int, harvest_date: str | None = None) -> dict:
    with get_conn() as conn:
        plot_or_404(conn, plot_id)
        return check_safety(conn, plot_id, harvest_date or date.today().isoformat())
