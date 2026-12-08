"""Postgres 适配层：把现有 sqlite3 风格的调用翻译成 psycopg。

只负责连接、占位符、RETURNING id 和 schema-per-tenant；
业务 SQL 仍保持 ? 占位符，repository 不需要改。
"""
from __future__ import annotations

import os

from .tenancy import DEFAULT_TENANT, current_tenant

DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()

_ID_TABLES = {
    "plots", "farm_operations", "pesticide_records", "yield_records",
    "recognitions", "batches", "residue_tests", "trace_hash_log",
    "agent_steps", "agent_proposals", "users",
}


class PostgresUnavailable(RuntimeError):
    pass


def is_postgres() -> bool:
    return DATABASE_URL.startswith("postgresql://") or DATABASE_URL.startswith(
        "postgresql+psycopg://")


def schema_name(tenant: str | None = None) -> str:
    name = tenant or current_tenant()
    if name == DEFAULT_TENANT:
        return "public"
    safe = "".join(c if c.isalnum() or c == "_" else "_" for c in name)
    return f"tenant_{safe}"


def _psycopg_url() -> str:
    return DATABASE_URL.replace("postgresql+psycopg://", "postgresql://")


def _table_of(sql: str) -> str | None:
    text = sql.lstrip()
    if not text.upper().startswith("INSERT INTO "):
        return None
    rest = text[len("INSERT INTO "):].strip()
    return rest.split("(", 1)[0].split()[0].strip('"').lower()


class PgCursor:
    def __init__(self, cursor, lastrowid=None, prefetched=None):
        self._cursor = cursor
        self._lastrowid = lastrowid
        self._prefetched = prefetched

    @property
    def lastrowid(self):
        return self._lastrowid

    @property
    def rowcount(self):
        return self._cursor.rowcount

    def fetchone(self):
        if self._prefetched is not None:
            row, self._prefetched = self._prefetched, None
            return row
        return self._cursor.fetchone()

    def fetchall(self):
        if self._prefetched is not None:
            rows = [self._prefetched]
            self._prefetched = None
            rows.extend(self._cursor.fetchall())
            return rows
        return self._cursor.fetchall()

    def __iter__(self):
        return iter(self.fetchall())


class PgConnection:
    def __init__(self, conn, schema: str):
        self._conn = conn
        self._schema = schema
        conn.execute(f'SET search_path TO "{schema}", public')

    def execute(self, sql: str, params=()):
        text = str(sql).replace("?", "%s")
        table = _table_of(text)
        if table in _ID_TABLES and "RETURNING" not in text.upper():
            text += " RETURNING id"
            cursor = self._conn.execute(text, tuple(params or ()))
            row = cursor.fetchone()
            return PgCursor(cursor, lastrowid=(row or {}).get("id"), prefetched=row)
        return PgCursor(self._conn.execute(text, tuple(params or ())))

    def executemany(self, sql: str, seq) -> None:
        text = str(sql).replace("?", "%s")
        with self._conn.cursor() as cursor:
            cursor.executemany(text, [tuple(row) for row in seq])

    def executescript(self, sql: str) -> None:
        for statement in str(sql).split(";"):
            if statement.strip():
                self._conn.execute(statement)

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()

    def close(self) -> None:
        self._conn.close()


def connect():
    if not is_postgres():
        raise PostgresUnavailable("DATABASE_URL 不是 Postgres")
    try:
        import psycopg
        from psycopg.rows import dict_row
    except ImportError as exc:
        raise PostgresUnavailable("未安装 psycopg，请 pip install 'psycopg[binary]'") from exc
    schema = schema_name()
    conn = psycopg.connect(_psycopg_url(), row_factory=dict_row)
    if schema != "public":
        with conn.cursor() as cur:
            cur.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')
        conn.commit()
    return PgConnection(conn, schema)


def list_schemas() -> list[str]:
    if not is_postgres():
        return []
    import psycopg
    with psycopg.connect(_psycopg_url()) as conn:
        rows = conn.execute(
            "SELECT schema_name FROM information_schema.schemata "
            "WHERE schema_name LIKE 'tenant_%' ORDER BY schema_name"
        ).fetchall()
    return [row[0] for row in rows]


def schema_exists(tenant: str | None = None) -> bool:
    if not is_postgres():
        return False
    import psycopg
    with psycopg.connect(_psycopg_url()) as conn:
        row = conn.execute(
            "SELECT 1 FROM information_schema.schemata WHERE schema_name=%s",
            (schema_name(tenant),),
        ).fetchone()
    return bool(row)
