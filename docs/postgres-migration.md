# 从 SQLite 迁移到 Postgres 的设计

当前项目刻意保持 SQLite 单文件，保证比赛/本地演示零运维。生产化时不是「把连接串换掉」那么简单，下面是实际要改的点。

## 1. 当前依赖 SQLite 的地方

| 位置 | SQLite 特性 | Postgres 改法 |
|---|---|---|
| `backend/db.py` | `sqlite3.connect`、`check_same_thread=False` | `psycopg`/`asyncpg` + 连接池 |
| 全部 repository | `?` 占位符 | `%s`（psycopg）或 SQLAlchemy 参数绑定 |
| 建表 | `PRAGMA journal_mode=WAL`、`AUTOINCREMENT` | 去掉 PRAGMA；`GENERATED ... AS IDENTITY` |
| 迁移 | 手写 `_migrate` 加列 | Alembic |
| 行对象 | `sqlite3.Row` / `dict(row)` | `dict_row` row factory |
| 多租户 | 每租户一个 `.db` 文件 | schema-per-tenant 或 `tenant_id` + RLS |
| 文本 JSON | `TEXT` 存 `json.dumps` | `JSONB`（保留文本兼容也可） |
| 并发写 | WAL + 文件锁 | MVCC、连接池、事务隔离 |

## 2. 推荐目标架构

```text
FastAPI
  └─ repository（SQLAlchemy Core 或 psycopg）
        └─ Postgres
             ├─ schema: tenant_farm_a
             ├─ schema: tenant_farm_b
             └─ schema: public（平台级：租户、账号、审计）
```

两种隔离方式：

1. **schema-per-tenant**：每个租户一套表，连接时 `SET search_path`；适合中等租户数。
2. **tenant_id + RLS**：所有业务表带 `tenant_id`，Postgres Row Level Security 强制过滤；适合租户多、需要跨租户统计。

当前 `database-per-tenant` 的语义最接近 schema-per-tenant，迁移成本最低。

## 3. 迁移步骤

1. **抽象连接层**
   - 新增 `DATABASE_URL`，repository 不再直接依赖 `sqlite3`；
   - 用 SQLAlchemy Core 或自建 `Database` 适配器统一占位符、row factory、事务。
2. **Alembic baseline（已完成）**
   - `migrations/versions/0001_initial.py` 与 `backend/db.py` 的 `SCHEMA` 共用定义；
   - SQLite 直接建表，Postgres 方言把 `AUTOINCREMENT/PRAGMA` 换成标准写法；
   - 测试覆盖 `upgrade head` / `downgrade base`；
   - 以后所有加列/索引都走 revision，不再手写 `_migrate`。
3. **数据类型**
   - `suggestion_json`、`detail`、`items_json`、`payload_json`、`answer_json` 改 `JSONB`；
   - 时间统一 `TIMESTAMPTZ`，应用层继续传 ISO 字符串也可以。
4. **多租户**
   - schema-per-tenant：租户开通时 `CREATE SCHEMA` + `alembic upgrade head`；
   - 或加 `tenant_id` 列 + RLS policy；
   - 公开溯源按 trace_code 查询时，需要平台级索引表 `trace_index(trace_code, tenant_id)`。
5. **数据迁移**
   - 写一次性脚本：读 SQLite → 写 Postgres；
   - 迁移后重算 `trace_hash_log` 链，确认 `record_hash/prev_hash` 一致；
   - 抽样比对行数、金额、批次状态、识别记录。
6. **双写/影子读**
   - 上线前先双写或影子读，比较 SQLite/Postgres 结果；
   - 确认后切读，再停 SQLite 写。
7. **测试**
   - 同一套 unittest 用 `DATABASE_URL=sqlite://...` 和 `postgresql://...` 各跑一遍；
   - 增加 RLS 越权测试、迁移 upgrade/downgrade 测试。

## 4. 验收标准

- `alembic upgrade head` 能从空库建出完整 schema；
- 全部 227 项测试在 Postgres 下通过；
- 租户 A 的 token 无法读到租户 B 的地块/批次/识别记录；
- 溯源链在迁移后校验通过；
- 连接池、慢查询日志、备份恢复演练完成。

## 5. 当前完成度

- 已完成：Alembic baseline、SQLite/Postgres 共用 schema 定义、迁移测试；
- 已完成：`backend/pg.py` 运行时适配层
  - psycopg 连接；
  - `?` → `%s`；
  - INSERT 自动追加 `RETURNING id`；
  - schema-per-tenant：default → `public`，其它租户 → `tenant_<name>`；
- 已提供 CI `postgres` job：Postgres 16 service + `tools/pg_smoke.py`，验证 schema、RETURNING、owner 过滤；
- 未完成：全量 227 项测试的真实 PG 运行、数据迁移脚本、RLS policy；
- 本机没有 PostgreSQL 实例/`psql`，适配层本地只做了单元测试（fake connection），真实 PG 只在 CI 上冒烟。

## 6. 为什么现在不直接换

- 当前演示/比赛环境没有 Postgres 运维条件；
- 直接改 repository 会同时动 100+ 条 SQL，容易引入回归；
- 先保留 SQLite 的零配置体验，把迁移路径、租户模型和测试基线准备好，再切生产库更稳。
