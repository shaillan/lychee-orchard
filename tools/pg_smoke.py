"""Postgres 冒烟：建 schema、写地块、按 owner 读取、清理。

    DATABASE_URL=postgresql://user:pass@host/db python tools/pg_smoke.py
"""
from __future__ import annotations

import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend import access, db, pg, tenancy  # noqa: E402
from backend.repositories import plots as plot_repo  # noqa: E402


def main() -> int:
    if not pg.is_postgres():
        print("DATABASE_URL 不是 Postgres，跳过", file=sys.stderr)
        return 1
    tenant = "smoke_" + uuid.uuid4().hex[:8]
    token = tenancy.use_tenant(tenant)
    try:
        db.init_db(tenant)
        with db.get_conn() as conn:
            plot_id = plot_repo.insert_plot(
                conn,
                type("P", (), {
                    "code": "PG-01", "name": "PG 地块", "variety": "妃子笑",
                    "area_mu": 1.0, "tree_count": 10, "planting_year": 2020,
                    "location": "smoke",
                })(),
                owner_id=1,
            )
        access_token = access.set_identity({"user_id": 1, "role": "farmer"})
        try:
            with db.get_conn() as conn:
                rows = plot_repo.list_plots(conn)
        finally:
            access.reset_identity(access_token)
        if not any(row["id"] == plot_id for row in rows):
            print("owner 过滤失败", file=sys.stderr)
            return 1
        print(f"PG smoke ok: schema={pg.schema_name(tenant)} plot_id={plot_id}")
        return 0
    finally:
        tenancy.reset_tenant(token)
        import psycopg
        with psycopg.connect(pg._psycopg_url(), autocommit=True) as conn:
            conn.execute(f'DROP SCHEMA IF EXISTS "{pg.schema_name(tenant)}" CASCADE')


if __name__ == "__main__":
    raise SystemExit(main())
