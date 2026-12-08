"""巡园 job 快照的 SQL 访问。"""
from __future__ import annotations

import json

from ..db import rows_to_dicts


def upsert(conn, job: dict) -> None:
    conn.execute(
        "INSERT INTO patrol_jobs("
        "job_id, user_id, patrol_id, status, total, done, failed, "
        "results_json, failures_json, report_json, error, created_at, updated_at"
        ") VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(job_id) DO UPDATE SET "
        "status=excluded.status, total=excluded.total, done=excluded.done, "
        "failed=excluded.failed, results_json=excluded.results_json, "
        "failures_json=excluded.failures_json, report_json=excluded.report_json, "
        "error=excluded.error, updated_at=excluded.updated_at",
        (
            job["job_id"], job.get("user_id"), job["patrol_id"], job["status"],
            job.get("total", 0), job.get("done", 0), job.get("failed", 0),
            json.dumps(job.get("results") or [], ensure_ascii=False),
            json.dumps(job.get("failures") or [], ensure_ascii=False),
            json.dumps(job.get("report"), ensure_ascii=False) if job.get("report") else None,
            job.get("error"), job["created_at"], job["updated_at"],
        ),
    )


def get(conn, job_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM patrol_jobs WHERE job_id=?", (job_id,)).fetchone()
    return _decode(row) if row else None


def list_jobs(conn, *, user_id: int | None, admin: bool, limit: int = 20) -> list[dict]:
    args: list = []
    sql = "SELECT * FROM patrol_jobs"
    if not admin:
        sql += " WHERE user_id=?"
        args.append(user_id)
    sql += " ORDER BY created_at DESC LIMIT ?"
    args.append(limit)
    return [_decode(row) for row in rows_to_dicts(conn.execute(sql, tuple(args)).fetchall())]


def mark_incomplete_failed(conn, now: str) -> int:
    cur = conn.execute(
        "UPDATE patrol_jobs SET status='failed', error=?, updated_at=? "
        "WHERE status IN ('queued','running')",
        ("服务重启，任务已中断", now),
    )
    return int(cur.rowcount or 0)


def _decode(row) -> dict:
    data = dict(row)
    for key, target in (("results_json", "results"), ("failures_json", "failures"),
                        ("report_json", "report")):
        raw = data.pop(key, None)
        data[target] = json.loads(raw) if raw else ([] if target != "report" else None)
    return data
