"""Postgres 适配层纯逻辑测试（不需要真实 Postgres）。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend import pg  # noqa: E402


class _Cursor:
    rowcount = 1

    def __init__(self, rows=None):
        self._rows = list(rows or [])

    def fetchone(self):
        return self._rows.pop(0) if self._rows else None

    def fetchall(self):
        rows, self._rows = self._rows, []
        return rows

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def executemany(self, sql, seq):
        self.executed = (sql, seq)


class _Conn:
    def __init__(self):
        self.executed = []

    def execute(self, sql, params=()):
        self.executed.append((sql, params))
        if "RETURNING id" in sql:
            return _Cursor([{"id": 7}])
        return _Cursor([])

    def cursor(self):
        return _Cursor()

    def commit(self):
        pass

    def rollback(self):
        pass

    def close(self):
        pass


class PgAdapterTest(unittest.TestCase):
    def test_table_detection(self):
        self.assertEqual(pg._table_of("INSERT INTO plots(code) VALUES(?)"), "plots")
        self.assertIsNone(pg._table_of("SELECT * FROM plots"))

    def test_schema_name(self):
        self.assertEqual(pg.schema_name("default"), "public")
        self.assertEqual(pg.schema_name("farm-a"), "tenant_farm_a")

    def test_placeholders_and_returning_rewrite(self):
        fake = _Conn()
        conn = pg.PgConnection(fake, "public")
        cur = conn.execute("INSERT INTO plots(code) VALUES(?)", ("A",))
        self.assertEqual(cur.lastrowid, 7)
        sql, params = fake.executed[-1]
        self.assertIn("VALUES(%s)", sql)
        self.assertTrue(sql.endswith("RETURNING id"))
        self.assertEqual(params, ("A",))

    def test_select_placeholder(self):
        fake = _Conn()
        conn = pg.PgConnection(fake, "public")
        conn.execute("SELECT * FROM plots WHERE id=?", (1,))
        sql, params = fake.executed[-1]
        self.assertIn("id=%s", sql)
        self.assertEqual(params, (1,))


if __name__ == "__main__":
    unittest.main()
