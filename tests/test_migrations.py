"""Alembic baseline：空库 upgrade head / downgrade base。"""
from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

# 兼容 Python 装在盘符根目录的机器（sys.prefix == "E:"）：site-packages 会变成
# 盘符相对路径，随 E: 盘记住的当前目录漂移。与 run.py / tools 里的兜底一致。
_site = os.path.join(os.path.dirname(os.path.abspath(sys.executable)), "Lib", "site-packages")
if os.path.isdir(_site) and _site not in sys.path:
    sys.path.insert(0, _site)

from alembic import command
from alembic.config import Config

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


class MigrationTest(unittest.TestCase):
    def test_upgrade_and_downgrade(self):
        path = Path(tempfile.mkdtemp(prefix="orchard-mig-")) / "db.sqlite"
        cfg = Config(str(ROOT / "alembic.ini"))
        cfg.set_main_option("script_location", str(ROOT / "migrations"))
        cfg.set_main_option("sqlalchemy.url", f"sqlite:///{path.as_posix()}")

        command.upgrade(cfg, "head")
        with closing(sqlite3.connect(path)) as conn:
            tables = {
                row[0] for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'")
            }
        self.assertTrue({"plots", "recognitions", "users", "agent_proposals",
                         "idempotency_keys"} <= tables)

        command.downgrade(cfg, "base")
        with closing(sqlite3.connect(path)) as conn:
            tables = {
                row[0] for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'")
            }
        self.assertNotIn("plots", tables)
        self.assertNotIn("users", tables)


if __name__ == "__main__":
    unittest.main()
