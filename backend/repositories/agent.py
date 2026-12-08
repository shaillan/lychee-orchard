"""Agent 运行记录与用药提案的 SQL 访问层。"""
from __future__ import annotations

import json
from datetime import datetime

from .. import access
from ..db import rows_to_dicts


def insert_proposal(
    conn,
    *,
    proposal_id: str,
    trace_id: str | None,
    recognition_id: int | None,
    plot_id: int,
    payload: dict,
    payload_hash: str,
    preview: dict,
    args: dict,
    harvest_date: str | None,
    expires_at: str,
    created_at: str,
) -> None:
    conn.execute(
        "INSERT INTO agent_proposals("
        "proposal_id, trace_id, recognition_id, plot_id, status, payload_json, payload_hash, "
        "preview_json, args_json, harvest_date, expires_at, created_at"
        ") VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            proposal_id, trace_id, recognition_id, plot_id, "pending",
            json.dumps(payload, ensure_ascii=False, sort_keys=True), payload_hash,
            json.dumps(preview, ensure_ascii=False), json.dumps(args, ensure_ascii=False),
            harvest_date, expires_at, created_at,
        ),
    )


def get_proposal(conn, proposal_id: str) -> dict | None:
    scope, scope_args = access.recognition_scope("recognition_id")
    row = conn.execute(
        f"SELECT * FROM agent_proposals WHERE proposal_id=? AND {scope}",
        (proposal_id, *scope_args),
    ).fetchone()
    return dict(row) if row else None


def list_proposals(conn, limit: int = 50, status: str | None = None) -> list[dict]:
    scope, scope_args = access.recognition_scope("recognition_id")
    sql = "SELECT * FROM agent_proposals WHERE " + scope
    args: list = list(scope_args)
    if status:
        sql += " AND status=?"
        args.append(status)
    sql += " ORDER BY id DESC LIMIT ?"
    args.append(limit)
    return rows_to_dicts(conn.execute(sql, tuple(args)).fetchall())


def claim_proposal(conn, proposal_id: str, *, now: str) -> bool:
    """把 pending 原子改成 processing；返回 False 表示已被别人处理或状态不对。"""
    cur = conn.execute(
        "UPDATE agent_proposals SET status='processing', decided_at=? "
        "WHERE proposal_id=? AND status='pending'",
        (now, proposal_id),
    )
    return cur.rowcount == 1


def finish_proposal(
    conn,
    proposal_id: str,
    *,
    status: str,
    decided_at: str,
    decided_by: str,
    note: str,
    pesticide_record_id: int | None = None,
    result: dict | None = None,
    error: str | None = None,
) -> None:
    conn.execute(
        "UPDATE agent_proposals SET status=?, decided_at=?, decided_by=?, decision_note=?, "
        "pesticide_record_id=?, result_json=?, error=? WHERE proposal_id=?",
        (
            status, decided_at, decided_by, note, pesticide_record_id,
            json.dumps(result, ensure_ascii=False) if result is not None else None,
            error, proposal_id,
        ),
    )


def upsert_run(
    conn,
    *,
    trace_id: str,
    recognition_id: int | None,
    plot_id: int | None,
    status: str,
    fallback_used: bool,
    fallback_reason: str | None,
    steps: int,
    planner_mode: str,
    prompt_version: str | None,
    llm_calls: int,
    repairs: int,
    latency_ms: int,
    total_tokens: int,
    answer: dict,
    created_at: str,
) -> None:
    conn.execute(
        "INSERT INTO agent_runs("
        "trace_id, recognition_id, plot_id, status, fallback_used, fallback_reason, steps, "
        "planner_mode, prompt_version, llm_calls, repairs, latency_ms, total_tokens, "
        "answer_json, created_at"
        ") VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(trace_id) DO UPDATE SET "
        "status=excluded.status, fallback_used=excluded.fallback_used, "
        "fallback_reason=excluded.fallback_reason, steps=excluded.steps, "
        "planner_mode=excluded.planner_mode, prompt_version=excluded.prompt_version, "
        "llm_calls=excluded.llm_calls, "
        "repairs=excluded.repairs, latency_ms=excluded.latency_ms, "
        "total_tokens=excluded.total_tokens, answer_json=excluded.answer_json",
        (
            trace_id, recognition_id, plot_id, status, 1 if fallback_used else 0,
            fallback_reason, steps, planner_mode, prompt_version, llm_calls, repairs, latency_ms,
            total_tokens, json.dumps(answer, ensure_ascii=False), created_at,
        ),
    )


def replace_steps(conn, trace_id: str, events: list[dict]) -> None:
    conn.execute("DELETE FROM agent_steps WHERE trace_id=?", (trace_id,))
    now = datetime.now().isoformat(timespec="seconds")
    conn.executemany(
        "INSERT INTO agent_steps(trace_id, step, event, tool, args_json, result_json, "
        "latency_ms, error_json, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
        [
            (
                trace_id, event.get("step"), event.get("event"), event.get("tool"),
                json.dumps(event.get("args") or {}, ensure_ascii=False),
                json.dumps(event.get("result_summary"), ensure_ascii=False),
                event.get("latency_ms"),
                json.dumps(event.get("error"), ensure_ascii=False) if event.get("error") else None,
                event.get("ts") or now,
            )
            for event in events
        ],
    )


def get_run(conn, trace_id: str) -> dict | None:
    scope, scope_args = access.recognition_scope("recognition_id")
    row = conn.execute(
        f"SELECT * FROM agent_runs WHERE trace_id=? AND {scope}",
        (trace_id, *scope_args),
    ).fetchone()
    if not row:
        return None
    run = dict(row)
    run["answer"] = json.loads(run.pop("answer_json") or "{}")
    run["steps"] = rows_to_dicts(conn.execute(
        "SELECT * FROM agent_steps WHERE trace_id=? ORDER BY id", (trace_id,),
    ).fetchall())
    for step in run["steps"]:
        step["args"] = json.loads(step.pop("args_json") or "{}")
        raw_result = step.pop("result_json")
        step["result"] = json.loads(raw_result) if raw_result else None
        raw_error = step.pop("error_json")
        step["error"] = json.loads(raw_error) if raw_error else None
    return run


def list_runs(conn, limit: int = 50) -> list[dict]:
    scope, scope_args = access.recognition_scope("recognition_id")
    rows = rows_to_dicts(conn.execute(
        "SELECT trace_id, recognition_id, plot_id, status, fallback_used, fallback_reason, "
        "steps, planner_mode, prompt_version, llm_calls, repairs, latency_ms, "
        "total_tokens, created_at "
        f"FROM agent_runs WHERE {scope} ORDER BY created_at DESC LIMIT ?",
        (*scope_args, limit),
    ).fetchall())
    return rows
