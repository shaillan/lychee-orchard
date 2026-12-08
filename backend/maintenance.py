"""定期清理：refresh token、幂等键、过期提案、Agent 运行记录。"""
from __future__ import annotations

from datetime import datetime, timedelta

from . import config
from .db import get_conn


def cleanup() -> dict:
    now = datetime.now()
    now_text = now.isoformat(timespec="seconds")
    idem_cutoff = (now - timedelta(days=config.IDEMPOTENCY_TTL_DAYS)).isoformat(
        timespec="seconds")
    run_cutoff = (now - timedelta(days=config.AGENT_RUN_RETENTION_DAYS)).isoformat(
        timespec="seconds")
    with get_conn() as conn:
        proposals = conn.execute(
            "UPDATE agent_proposals SET status='expired', error='已过期自动关闭' "
            "WHERE status='pending' AND expires_at IS NOT NULL AND expires_at < ?",
            (now_text,),
        ).rowcount
        old_runs = [row["trace_id"] for row in conn.execute(
            "SELECT trace_id FROM agent_runs WHERE created_at < ?", (run_cutoff,)
        ).fetchall()]
        if old_runs:
            marks = ",".join("?" for _ in old_runs)
            conn.execute(f"DELETE FROM agent_steps WHERE trace_id IN ({marks})", old_runs)
            conn.execute(f"DELETE FROM agent_runs WHERE trace_id IN ({marks})", old_runs)
        idem = conn.execute(
            "DELETE FROM idempotency_keys WHERE created_at < ?", (idem_cutoff,)
        ).rowcount
        tokens = conn.execute(
            "DELETE FROM refresh_tokens WHERE expires_at < ? OR "
            "(revoked_at IS NOT NULL AND revoked_at < ?)",
            (now_text, (now - timedelta(days=config.REFRESH_CLEANUP_DAYS)).isoformat(
                timespec="seconds")),
        ).rowcount
    return {
        "expired_proposals": int(proposals or 0),
        "deleted_agent_runs": len(old_runs),
        "deleted_idempotency_keys": int(idem or 0),
        "deleted_refresh_tokens": int(tokens or 0),
    }
