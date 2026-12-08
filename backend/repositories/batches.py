"""批次、冷链、农残检测的数据访问。"""
from __future__ import annotations

import json
from datetime import datetime

from .. import access
from ..db import rows_to_dicts


def insert_batch(conn, *, batch_no: str, plot_id: int, variety: str, harvest_date: str,
                 packaging_seq: int, status: str, block_reason: str | None,
                 harvest_at: str | None) -> int:
    cur = conn.execute(
        "INSERT INTO batches(batch_no, plot_id, variety, harvest_date, trace_code, packaging_seq, "
        "status, block_reason, detection_report, packaging_info, logistics, harvest_at, created_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (batch_no, plot_id, variety, harvest_date, batch_no, packaging_seq, status,
         block_reason, "待检测", "5kg 泡沫箱 · 冷链", "", harvest_at,
         datetime.now().isoformat(timespec="seconds")),
    )
    return int(cur.lastrowid)


def list_batches(conn) -> list[dict]:
    condition, args = access.plot_scope("p")
    return rows_to_dicts(conn.execute(
        f"SELECT b.*, p.name AS plot_name FROM batches b JOIN plots p ON p.id=b.plot_id "
        f"WHERE {condition} ORDER BY b.created_at DESC", tuple(args)
    ).fetchall())


def get_by_batch_no(conn, batch_no: str) -> dict | None:
    row = conn.execute("SELECT * FROM batches WHERE batch_no=?", (batch_no,)).fetchone()
    return dict(row) if row else None


def get_by_trace_code(conn, code: str) -> dict | None:
    row = conn.execute("SELECT * FROM batches WHERE trace_code=?", (code,)).fetchone()
    return dict(row) if row else None


def get_by_id(conn, batch_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM batches WHERE id=?", (batch_id,)).fetchone()
    return dict(row) if row else None


def update_batch(conn, batch_id: int, **fields) -> None:
    if not fields:
        return
    columns = ", ".join(f"{key}=?" for key in fields)
    conn.execute(f"UPDATE batches SET {columns} WHERE id=?", (*fields.values(), batch_id))


def insert_residue(conn, *, batch_id: int, tested_at: str, lab: str, conclusion: str,
                   items: list[dict], report_url: str | None, operator: str,
                   note: str) -> int:
    cur = conn.execute(
        "INSERT INTO residue_tests(batch_id, tested_at, lab, conclusion, items_json, "
        "report_url, operator, note, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
        (batch_id, tested_at, lab, conclusion, json.dumps(items, ensure_ascii=False),
         report_url, operator, note, datetime.now().isoformat(timespec="seconds")),
    )
    return int(cur.lastrowid)


def list_residues(conn, batch_id: int) -> list[dict]:
    return rows_to_dicts(conn.execute(
        "SELECT * FROM residue_tests WHERE batch_id=? ORDER BY tested_at DESC, id DESC",
        (batch_id,),
    ).fetchall())


def trace_operations(conn, plot_id: int, harvest_date: str) -> list[dict]:
    return rows_to_dicts(conn.execute(
        "SELECT operation_type, operator, operation_date FROM farm_operations "
        "WHERE plot_id=? AND operation_date <= ? AND voided_at IS NULL "
        "ORDER BY operation_date DESC LIMIT 12",
        (plot_id, harvest_date),
    ).fetchall())


def trace_pesticides(conn, plot_id: int, harvest_date: str) -> tuple[int, dict | None, list[dict]]:
    count = conn.execute(
        "SELECT COUNT(*) AS c FROM pesticide_records WHERE plot_id=? AND apply_time <= ? "
        "AND voided_at IS NULL", (plot_id, harvest_date),
    ).fetchone()["c"]
    last = conn.execute(
        "SELECT * FROM pesticide_records WHERE plot_id=? AND apply_time <= ? "
        "AND voided_at IS NULL ORDER BY apply_time DESC LIMIT 1", (plot_id, harvest_date),
    ).fetchone()
    rows = rows_to_dicts(conn.execute(
        "SELECT pesticide_name, cas_no, operator, apply_time, safe_interval_days "
        "FROM pesticide_records WHERE plot_id=? AND apply_time <= ? AND voided_at IS NULL "
        "ORDER BY apply_time DESC LIMIT 12", (plot_id, harvest_date),
    ).fetchall())
    return int(count), (dict(last) if last else None), rows


def trace_hashes(conn, batch_id: int) -> list[dict]:
    return rows_to_dicts(conn.execute(
        "SELECT record_hash, prev_hash, payload_summary, created_at FROM trace_hash_log "
        "WHERE batch_id=? ORDER BY id", (batch_id,),
    ).fetchall())
