"""运行时 Alembic 入口：SQLite 数据库初始化/升级统一走 revision。"""
from __future__ import annotations

import os
from pathlib import Path

BASELINE_REVISION = "0001_initial"


def _config(db_path: Path):
    from alembic.config import Config

    root = Path(__file__).resolve().parent.parent
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "migrations"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path.as_posix()}")
    return cfg


def _run(db_path: Path, action) -> None:
    if str(db_path) == ":memory:":
        return
    old = os.environ.pop("DATABASE_URL", None)
    try:
        action(_config(db_path))
    finally:
        if old is not None:
            os.environ["DATABASE_URL"] = old


def upgrade_sqlite(db_path: Path) -> None:
    """对指定 SQLite 文件执行 alembic upgrade head。"""
    from alembic import command
    _run(db_path, lambda cfg: command.upgrade(cfg, "head"))


def stamp_sqlite(db_path: Path) -> None:
    """新建库已经由 SCHEMA 建好，只需登记 baseline，避免每次重跑 DDL。"""
    from alembic import command
    _run(db_path, lambda cfg: command.stamp(cfg, "head"))
