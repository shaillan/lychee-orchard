"""Agent 用药提案：创建、查询、人工确认/拒绝。

核心原则：
- 提案本身不写台账；只有显式确认才写；
- 确认时重新校验登记药剂、安全间隔期和识别记录状态，不信任提案里的旧结论；
- 重复确认幂等，返回第一次的写入结果。
"""
from __future__ import annotations

import hashlib
import json
import logging
import uuid
from datetime import date, datetime, timedelta

from .. import config
from ..db import get_conn
from ..repositories import agent as repo
from . import audit
from . import pesticides as pesticide_service
from .safety import SafetyDateError, UnknownPesticideError, build_pesticide_payload, check_safety

logger = logging.getLogger(__name__)


class ProposalNotFoundError(LookupError):
    pass


class ProposalStateError(RuntimeError):
    """提案状态不允许当前操作（已确认/已拒绝/处理中）。"""


class ProposalExpiredError(ProposalStateError):
    pass


class ProposalBlockedError(RuntimeError):
    """确认时重新校验未通过。"""


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _hash(payload: dict) -> str:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _decode(row: dict) -> dict:
    row = dict(row)
    for key in ("payload_json", "preview_json", "args_json", "result_json"):
        if row.get(key):
            try:
                row[key.replace("_json", "")] = json.loads(row[key])
            except (TypeError, ValueError):
                row[key.replace("_json", "")] = None
    return row


def create_proposal(
    *,
    trace_id: str | None,
    recognition_id: int | None,
    plot_id: int,
    payload: dict,
    preview: dict,
    args: dict,
    harvest_date: str | None = None,
) -> dict:
    now = datetime.now()
    proposal_id = "ap_" + uuid.uuid4().hex[:16]
    expires_at = (now + timedelta(minutes=config.AGENT_PROPOSAL_TTL_MINUTES)).isoformat(
        timespec="seconds")
    with get_conn() as conn:
        repo.insert_proposal(
            conn,
            proposal_id=proposal_id,
            trace_id=trace_id,
            recognition_id=recognition_id,
            plot_id=plot_id,
            payload=payload,
            payload_hash=_hash(payload),
            preview=preview,
            args=args,
            harvest_date=harvest_date,
            expires_at=expires_at,
            created_at=now.isoformat(timespec="seconds"),
        )
    return {"proposal_id": proposal_id, "expires_at": expires_at}


def get_proposal(proposal_id: str) -> dict | None:
    with get_conn() as conn:
        row = repo.get_proposal(conn, proposal_id)
        return _decode(row) if row else None


def list_proposals(limit: int = 50, status: str | None = None) -> list[dict]:
    with get_conn() as conn:
        return [_decode(row) for row in repo.list_proposals(conn, limit, status)]


def confirm_proposal(proposal_id: str, *, actor: str = "果农", note: str = "") -> dict:
    blocked: tuple[type[Exception], str] | None = None
    already_finished = False
    with get_conn() as conn:
        row = repo.get_proposal(conn, proposal_id)
        if not row:
            raise ProposalNotFoundError("提案不存在")
        if row["status"] == "confirmed":
            result = json.loads(row["result_json"] or "{}")
            result.setdefault("proposal_id", proposal_id)
            result["idempotent"] = True
            return result
        if row["status"] == "rejected":
            raise ProposalStateError("提案已被拒绝，不能确认")
        if row["status"] != "pending":
            raise ProposalStateError(f"提案当前状态为 {row['status']}，不能确认")

        now_dt = datetime.now()
        if row["expires_at"]:
            try:
                if now_dt > datetime.fromisoformat(row["expires_at"]):
                    repo.finish_proposal(
                        conn, proposal_id, status="expired", decided_at=_now(),
                        decided_by=actor, note=note,
                        error="提案已过期，请重新诊断生成新提案",
                    )
                    blocked = (ProposalExpiredError, "提案已过期，请重新诊断生成新提案")
                    already_finished = True
            except ValueError:
                pass

        payload = json.loads(row["payload_json"] or "{}")
        args = json.loads(row["args_json"] or "{}")
        if blocked is None and _hash(payload) != row["payload_hash"]:
            blocked = (ProposalBlockedError, "提案内容校验失败，请重新生成")

        if blocked is None and row["recognition_id"]:
            recognition = conn.execute(
                "SELECT status FROM recognitions WHERE id=?", (row["recognition_id"],),
            ).fetchone()
            if recognition and recognition["status"] != "pending":
                blocked = (ProposalBlockedError, "该识别记录已处置，不能再确认用药提案")

        planned = row["harvest_date"] or args.get("harvest_date")
        if blocked is None and not planned and args.get("days_to_harvest") is not None:
            planned = (date.today() + timedelta(days=int(args["days_to_harvest"]))).isoformat()

        fresh = None
        if blocked is None:
            try:
                fresh = build_pesticide_payload(
                    plot_id=row["plot_id"],
                    pesticide_name=payload.get("pesticide_name", ""),
                    cas_no=payload.get("cas_no"),
                    dosage=payload.get("dosage", ""),
                    dilution=payload.get("dilution", ""),
                    application_method=payload.get("application_method", "叶面喷雾"),
                    operator=actor,
                    apply_time=None,
                    days_to_harvest=args.get("days_to_harvest"),
                )
                if planned and fresh["earliest_harvest_date"] > planned:
                    blocked = (
                        ProposalBlockedError,
                        f"按今天施药，最早 {fresh['earliest_harvest_date']} 可采，"
                        f"晚于计划采收日 {planned}",
                    )
                elif planned:
                    safety = check_safety(conn, row["plot_id"], planned)
                    if not safety.get("safe"):
                        blocked = (ProposalBlockedError, safety.get("message") or "安全间隔期未满足")
            except (UnknownPesticideError, SafetyDateError) as exc:
                blocked = (ProposalBlockedError, str(exc))

        if blocked is not None:
            if not already_finished:
                repo.finish_proposal(
                    conn, proposal_id, status="blocked", decided_at=_now(),
                    decided_by=actor, note=note, error=blocked[1],
                )
        else:
            if not repo.claim_proposal(conn, proposal_id, now=_now()):
                raise ProposalStateError("提案已被其他操作处理，请刷新后重试")
            assert fresh is not None
            written = pesticide_service.write_pesticide(
                conn,
                plot_id=row["plot_id"],
                pesticide_name=fresh["pesticide_name"],
                cas_no=fresh["cas_no"],
                dosage=fresh["dosage"],
                dilution=fresh["dilution"],
                application_method=fresh["application_method"],
                operator=actor,
                apply_time=fresh["apply_time"],
                days_to_harvest=fresh.get("days_to_harvest"),
            )
            if row["recognition_id"]:
                conn.execute(
                    "UPDATE recognitions SET status='handled', handled_at=?, "
                    "handle_method='pesticide', pesticide_record_id=?, handle_note=? "
                    "WHERE id=? AND status='pending'",
                    (_now(), written["id"], f"Agent 提案确认：{note or '用户确认'}",
                     row["recognition_id"]),
                )
            result = {
                "proposal_id": proposal_id,
                "status": "confirmed",
                "pesticide_record_id": written["id"],
                "record": written,
                "confirmed_at": _now(),
                "confirmed_by": actor,
            }
            repo.finish_proposal(
                conn, proposal_id, status="confirmed", decided_at=_now(),
                decided_by=actor, note=note, pesticide_record_id=written["id"],
                result=result,
            )
            audit.write("proposal_confirm", actor=actor, target=proposal_id,
                        detail=f"pesticide_record_id={written['id']}", conn=conn)
            return result

    assert blocked is not None
    raise blocked[0](blocked[1])


def reject_proposal(proposal_id: str, *, actor: str = "果农", note: str = "") -> dict:
    with get_conn() as conn:
        row = repo.get_proposal(conn, proposal_id)
        if not row:
            raise ProposalNotFoundError("提案不存在")
        if row["status"] == "rejected":
            return {
                "proposal_id": proposal_id, "status": "rejected",
                "rejected_at": row["decided_at"], "rejected_by": row["decided_by"],
                "idempotent": True,
            }
        if row["status"] == "confirmed":
            raise ProposalStateError("提案已确认并写入台账，不能拒绝")
        if row["status"] != "pending":
            raise ProposalStateError(f"提案当前状态为 {row['status']}，不能拒绝")
        decided_at = _now()
        repo.finish_proposal(
            conn, proposal_id, status="rejected", decided_at=decided_at,
            decided_by=actor, note=note,
        )
        audit.write("proposal_reject", actor=actor, target=proposal_id, detail=note, conn=conn)
        return {"proposal_id": proposal_id, "status": "rejected",
                "rejected_at": decided_at, "rejected_by": actor}
