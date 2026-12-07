"""initial schema

Revision ID: 0001_initial
Revises:
Create Date: 2026-12-07

与 backend/db.py 的 SCHEMA 共用一份定义；SQLite 直接建表，Postgres
把 AUTOINCREMENT/PRAGMA 换成标准写法。
"""
from __future__ import annotations

from alembic import op

from backend.db import schema_statements

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None

_TABLES = [
    "refresh_tokens", "users", "idempotency_keys", "agent_proposals",
    "agent_steps", "agent_runs", "settings", "trace_hash_log",
    "residue_tests", "batches", "recognitions", "yield_records",
    "pesticide_records", "farm_operations", "plots",
]


def upgrade() -> None:
    dialect = op.get_bind().dialect.name
    for statement in schema_statements(dialect):
        op.execute(statement)


def downgrade() -> None:
    for table in _TABLES:
        op.execute(f"DROP TABLE IF EXISTS {table}")
