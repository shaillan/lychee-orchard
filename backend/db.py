"""SQLite access layer: connection helpers + schema bootstrap."""
from __future__ import annotations

import os
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path

from . import pg
from .tenancy import DEFAULT_TENANT, current_tenant, normalize_tenant

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = Path(os.environ.get("ORCHARD_DB", DATA_DIR / "orchard.db"))
_INIT_LOCK = threading.Lock()
_PG_READY: set[str] = set()

SCHEMA = """
PRAGMA journal_mode = WAL;

CREATE TABLE IF NOT EXISTS plots (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    code          TEXT NOT NULL UNIQUE,
    name          TEXT NOT NULL,
    variety       TEXT NOT NULL,
    area_mu       REAL NOT NULL,
    tree_count    INTEGER NOT NULL,
    planting_year INTEGER NOT NULL,
    location      TEXT,
    owner_id      INTEGER,                    -- 同一租户内的用户级归属；NULL = 管理/公共
    created_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_plots_owner ON plots(owner_id);


CREATE TABLE IF NOT EXISTS farm_operations (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    plot_id        INTEGER NOT NULL REFERENCES plots(id),
    operation_type TEXT NOT NULL,
    operator       TEXT NOT NULL,
    operation_date TEXT NOT NULL,
    detail         TEXT,
    images         TEXT,
    voided_at      TEXT,                              -- 作废时间（记录不可改删，只能作废重录）
    void_reason    TEXT,
    voided_by      TEXT,
    created_at     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_op_plot_date ON farm_operations(plot_id, operation_date);

-- 用药台账独立建表：合规性字段强制落库，不塞进农事记录 JSON
CREATE TABLE IF NOT EXISTS pesticide_records (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    plot_id             INTEGER NOT NULL REFERENCES plots(id),
    pesticide_name      TEXT NOT NULL,
    cas_no              TEXT,
    dosage              TEXT,
    dilution            TEXT,
    application_method  TEXT,
    operator            TEXT NOT NULL,
    apply_time          TEXT NOT NULL,
    safe_interval_days  INTEGER NOT NULL,
    target_pest         TEXT,
    days_to_harvest     INTEGER,
    voided_at           TEXT,                         -- 作废时间；作废记录不再参与安全间隔期与合规统计
    void_reason         TEXT,
    voided_by           TEXT,
    created_at          TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pest_plot_time ON pesticide_records(plot_id, apply_time);

CREATE TABLE IF NOT EXISTS yield_records (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    plot_id         INTEGER NOT NULL REFERENCES plots(id),
    season          INTEGER NOT NULL,
    estimated_yield REAL,
    actual_yield    REAL,
    UNIQUE(plot_id, season)
);

CREATE TABLE IF NOT EXISTS recognitions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    plot_id         INTEGER REFERENCES plots(id),
    user_id         TEXT,
    image_url       TEXT,
    detected_class  TEXT,
    confidence      REAL,
    bbox            TEXT,
    suggestion_text TEXT,
    suggestion_json TEXT,
    is_mock         INTEGER DEFAULT 1,
    status          TEXT NOT NULL DEFAULT 'pending',  -- pending | handled | ignored | false_positive
    handled_at      TEXT,
    handle_method   TEXT,                              -- pesticide | operation | ignore | false_positive
    handle_note     TEXT,
    pesticide_record_id INTEGER,                       -- 用药处置回链 pesticide_records.id
    operation_id    INTEGER,                           -- 农事处置回链 farm_operations.id
    patrol_id       TEXT,                              -- 同一次「进园巡拍」共享的批次号
    actual_class    TEXT,                              -- 人工纠错后的真实类别（回流为评测/训练数据）
    created_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_rec_created ON recognitions(created_at);
CREATE INDEX IF NOT EXISTS idx_rec_plot_created ON recognitions(plot_id, created_at);

CREATE TABLE IF NOT EXISTS batches (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_no        TEXT NOT NULL UNIQUE,
    plot_id         INTEGER NOT NULL REFERENCES plots(id),
    variety         TEXT NOT NULL,
    harvest_date    TEXT NOT NULL,
    trace_code      TEXT NOT NULL UNIQUE,
    packaging_seq   INTEGER DEFAULT 1,
    status          TEXT NOT NULL,          -- released | blocked
    block_reason    TEXT,
    detection_report TEXT,
    packaging_info  TEXT,
    logistics       TEXT,
    harvest_at      TEXT,                   -- 离树时间；为空时按 harvest_date 06:00 估算
    precooled_at    TEXT,                   -- 预冷完成
    shipped_at      TEXT,                   -- 装车发运
    arrived_at      TEXT,                   -- 到货
    created_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_batch_plot_status ON batches(plot_id, status);

-- 农残快检记录：报告图 + 检测项 + 结论，不合格会把批次改为 blocked
CREATE TABLE IF NOT EXISTS residue_tests (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id    INTEGER NOT NULL REFERENCES batches(id),
    tested_at   TEXT NOT NULL,
    lab         TEXT,
    conclusion  TEXT NOT NULL,              -- 合格 | 不合格 | 待复检
    items_json  TEXT,                       -- [{name,value,unit,limit,passed}]
    report_url  TEXT,                       -- /static/uploads/xxx.jpg
    operator    TEXT,
    note        TEXT,
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_residue_batch ON residue_tests(batch_id);

-- 追加式哈希日志：每条记录携带上一条哈希，形成可校验的链
CREATE TABLE IF NOT EXISTS trace_hash_log (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id        INTEGER NOT NULL REFERENCES batches(id),
    record_hash     TEXT NOT NULL,
    prev_hash       TEXT NOT NULL,
    payload_summary TEXT,
    payload_json    TEXT,                    -- 存证原文，校验时据此重算哈希
    created_at      TEXT NOT NULL
);

-- 通用键值设置：目前只存 weather_region（前端可改的天气地区）
CREATE TABLE IF NOT EXISTS settings (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,                -- JSON 文本
    updated_at TEXT NOT NULL
);

-- Agent 运行记录：一次诊断一行，轨迹事件拆到 agent_steps
CREATE TABLE IF NOT EXISTS agent_runs (
    trace_id       TEXT PRIMARY KEY,
    recognition_id INTEGER,
    plot_id        INTEGER,
    status         TEXT NOT NULL,
    fallback_used  INTEGER NOT NULL DEFAULT 0,
    fallback_reason TEXT,
    steps          INTEGER NOT NULL DEFAULT 0,
    planner_mode   TEXT,
    prompt_version TEXT,
    llm_calls      INTEGER NOT NULL DEFAULT 0,
    repairs        INTEGER NOT NULL DEFAULT 0,
    latency_ms     INTEGER NOT NULL DEFAULT 0,
    total_tokens   INTEGER NOT NULL DEFAULT 0,
    answer_json    TEXT,
    created_at     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_agent_runs_created ON agent_runs(created_at);
CREATE INDEX IF NOT EXISTS idx_agent_runs_recognition ON agent_runs(recognition_id);

CREATE TABLE IF NOT EXISTS agent_steps (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    trace_id    TEXT NOT NULL,
    step        INTEGER,
    event       TEXT NOT NULL,
    tool        TEXT,
    args_json   TEXT,
    result_json TEXT,
    latency_ms  INTEGER,
    error_json  TEXT,
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_agent_steps_trace ON agent_steps(trace_id, id);

-- Agent 用药提案：propose-only，确认后才写 pesticide_records
CREATE TABLE IF NOT EXISTS agent_proposals (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    proposal_id         TEXT NOT NULL UNIQUE,
    trace_id            TEXT,
    recognition_id      INTEGER,
    plot_id             INTEGER NOT NULL,
    status              TEXT NOT NULL DEFAULT 'pending',  -- pending|processing|confirmed|rejected|expired|blocked
    payload_json        TEXT NOT NULL,
    payload_hash        TEXT NOT NULL,
    preview_json        TEXT,
    args_json           TEXT,
    harvest_date        TEXT,
    expires_at          TEXT,
    created_at          TEXT NOT NULL,
    decided_at          TEXT,
    decided_by          TEXT,
    decision_note       TEXT,
    pesticide_record_id INTEGER,
    result_json         TEXT,
    error               TEXT
);
CREATE INDEX IF NOT EXISTS idx_agent_proposals_status ON agent_proposals(status, created_at);
CREATE INDEX IF NOT EXISTS idx_agent_proposals_recognition ON agent_proposals(recognition_id);

-- 幂等键：同一租户内，同一 Idempotency-Key + 方法 + 路径只执行一次
CREATE TABLE IF NOT EXISTS idempotency_keys (
    key           TEXT NOT NULL,
    method        TEXT NOT NULL,
    path          TEXT NOT NULL,
    request_hash  TEXT NOT NULL,
    status_code   INTEGER NOT NULL DEFAULT 200,
    response_json TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    PRIMARY KEY (key, method, path)
);

-- 租户内用户：密码用 PBKDF2-SHA256 存储，不存明文
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role          TEXT NOT NULL DEFAULT 'farmer',
    display_name  TEXT,
    created_at    TEXT NOT NULL
);

-- 刷新令牌只存 SHA-256 哈希，支持轮换与吊销
CREATE TABLE IF NOT EXISTS refresh_tokens (
    token_hash TEXT PRIMARY KEY,
    username   TEXT NOT NULL,
    user_id    INTEGER,
    role       TEXT NOT NULL DEFAULT 'farmer',
    expires_at TEXT NOT NULL,
    revoked_at TEXT,
    created_at TEXT NOT NULL
);

-- 巡园 job 快照：内存队列重启后仍能查询状态（不能续跑）
CREATE TABLE IF NOT EXISTS patrol_jobs (
    job_id       TEXT PRIMARY KEY,
    user_id      INTEGER,
    patrol_id    TEXT NOT NULL,
    status       TEXT NOT NULL,
    total        INTEGER NOT NULL DEFAULT 0,
    done         INTEGER NOT NULL DEFAULT 0,
    failed       INTEGER NOT NULL DEFAULT 0,
    results_json TEXT,
    failures_json TEXT,
    report_json  TEXT,
    error        TEXT,
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_patrol_jobs_user ON patrol_jobs(user_id, created_at);

-- 登录失败计数：同一租户内按用户名锁定
CREATE TABLE IF NOT EXISTS login_attempts (
    username    TEXT PRIMARY KEY,
    failures    INTEGER NOT NULL DEFAULT 0,
    locked_until TEXT,
    updated_at  TEXT NOT NULL
);

-- 管理/安全审计：登录、提案确认、租户/地块授权等
CREATE TABLE IF NOT EXISTS audit_log (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    actor      TEXT,
    action     TEXT NOT NULL,
    target     TEXT,
    detail     TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_created ON audit_log(created_at);

-- 地块授权：technician / 协作用户可被授权查看指定地块
CREATE TABLE IF NOT EXISTS plot_assignments (
    plot_id    INTEGER NOT NULL REFERENCES plots(id),
    user_id    INTEGER NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    PRIMARY KEY (plot_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_assign_user ON plot_assignments(user_id);
"""


def tenant_db_path(tenant: str | None = None) -> Path:
    """默认租户沿用 ORCHARD_DB；其它租户放在同级 tenants/ 目录。"""
    name = normalize_tenant(tenant or current_tenant())
    if name == DEFAULT_TENANT or str(DB_PATH) == ":memory:":
        return DB_PATH
    return DB_PATH.parent / "tenants" / f"{name}.db"


def tenant_db_exists(tenant: str | None = None) -> bool:
    if pg.is_postgres():
        return pg.schema_exists(tenant)
    path = tenant_db_path(tenant)
    return path.exists() and path.stat().st_size > 0


def _connect_path(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _initialize_path(path: Path) -> None:
    if str(path) == ":memory:":
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with _INIT_LOCK:
        conn = _connect_path(path)
        try:
            conn.executescript(SCHEMA)
            _migrate(conn)
            conn.commit()
        finally:
            conn.close()


def _pg_initialize(tenant: str | None = None) -> None:
    conn = pg.connect()
    try:
        for statement in schema_statements("postgresql"):
            conn.execute(statement)
        from .migrations import BASELINE_REVISION
        conn.execute(
            "CREATE TABLE IF NOT EXISTS alembic_version "
            "(version_num VARCHAR(32) NOT NULL PRIMARY KEY)")
        conn.execute(
            "INSERT INTO alembic_version(version_num) VALUES (?) "
            "ON CONFLICT(version_num) DO NOTHING",
            (BASELINE_REVISION,),
        )
        conn.commit()
    finally:
        conn.close()
    _PG_READY.add(normalize_tenant(tenant or current_tenant()))


def _ensure_pg_ready() -> None:
    tenant = current_tenant()
    if tenant in _PG_READY:
        return
    with _INIT_LOCK:
        if tenant in _PG_READY:
            return
        _pg_initialize(tenant)


def connect():
    if pg.is_postgres():
        _ensure_pg_ready()
        return pg.connect()
    path = tenant_db_path()
    if not path.exists() or path.stat().st_size == 0:
        _initialize_path(path)
    return _connect_path(path)


@contextmanager
def get_conn():
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(tenant: str | None = None) -> None:
    if pg.is_postgres():
        _pg_initialize(tenant)
        return
    _initialize_path(tenant_db_path(tenant))


def _migrate(conn) -> None:
    """轻量迁移：给已存在的旧库补列，无需删库重建。"""
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(trace_hash_log)")}
    if "payload_json" not in columns:
        conn.execute("ALTER TABLE trace_hash_log ADD COLUMN payload_json TEXT")

    refresh_columns = {row["name"] for row in conn.execute("PRAGMA table_info(refresh_tokens)")}
    if "user_id" not in refresh_columns:
        conn.execute("ALTER TABLE refresh_tokens ADD COLUMN user_id INTEGER")

    # 用户级数据归属：旧库补 owner_id；已有数据保持 NULL（管理员/公共可见）
    plot_columns = {row["name"] for row in conn.execute("PRAGMA table_info(plots)")}
    if "owner_id" not in plot_columns:
        conn.execute("ALTER TABLE plots ADD COLUMN owner_id INTEGER")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_plots_owner ON plots(owner_id)")

    # 识别→处置闭环：旧库补状态列（status 带默认值，旧行自动回填 pending）
    rec_columns = {row["name"] for row in conn.execute("PRAGMA table_info(recognitions)")}
    if "status" not in rec_columns:
        conn.execute("ALTER TABLE recognitions ADD COLUMN status TEXT NOT NULL DEFAULT 'pending'")
        conn.execute("ALTER TABLE recognitions ADD COLUMN handled_at TEXT")
        conn.execute("ALTER TABLE recognitions ADD COLUMN handle_method TEXT")
        conn.execute("ALTER TABLE recognitions ADD COLUMN handle_note TEXT")
        conn.execute("ALTER TABLE recognitions ADD COLUMN pesticide_record_id INTEGER")
        conn.execute("ALTER TABLE recognitions ADD COLUMN operation_id INTEGER")

    # 巡园批次号：旧库补列 + 索引
    if "patrol_id" not in rec_columns:
        conn.execute("ALTER TABLE recognitions ADD COLUMN patrol_id TEXT")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_rec_patrol ON recognitions(patrol_id)")

    # 识别纠错回流：记录人工判定的真实类别
    if "actual_class" not in rec_columns:
        conn.execute("ALTER TABLE recognitions ADD COLUMN actual_class TEXT")

    # 台账留痕：农事/用药记录只作废、不修改，作废字段用于审计
    for table in ("farm_operations", "pesticide_records"):
        columns = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
        for column in ("voided_at", "void_reason", "voided_by"):
            if column not in columns:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} TEXT")

    # 采后冷链：旧库补四个时间戳
    batch_columns = {row["name"] for row in conn.execute("PRAGMA table_info(batches)")}
    for column in ("harvest_at", "precooled_at", "shipped_at", "arrived_at"):
        if column not in batch_columns:
            conn.execute(f"ALTER TABLE batches ADD COLUMN {column} TEXT")


def schema_statements(dialect: str = "sqlite") -> list[str]:
    """返回可逐条执行的建表语句。

    SQLite 用当前 SCHEMA；Postgres 把 AUTOINCREMENT/PRAGMA 换成标准写法。
    Alembic baseline 与本地建库共用这份定义，避免两套 schema 漂移。
    """
    text = SCHEMA
    if dialect != "sqlite":
        text = text.replace("PRAGMA journal_mode = WAL;", "")
        text = text.replace(
            "INTEGER PRIMARY KEY AUTOINCREMENT", "SERIAL PRIMARY KEY")
    return [stmt.strip() for stmt in text.split(";") if stmt.strip()]


def rows_to_dicts(rows) -> list[dict]:
    return [dict(r) for r in rows]
