"""租户上下文。

SQLite 演示环境采用 database-per-tenant：每个租户一个独立数据库文件，
从物理上隔离数据，避免「只给部分表加 tenant_id」造成越权读取。
生产环境换 Postgres 时，可以平滑换成 schema-per-tenant 或行级 tenant_id。
"""
from __future__ import annotations

import re
from contextvars import ContextVar, Token

DEFAULT_TENANT = "default"
_TENANT_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_TENANT: ContextVar[str] = ContextVar("tenant_id", default=DEFAULT_TENANT)


class TenantError(ValueError):
    pass


def normalize_tenant(value: str | None) -> str:
    text = str(value or "").strip()
    if not text:
        return DEFAULT_TENANT
    if not _TENANT_RE.fullmatch(text):
        raise TenantError("租户标识只允许字母、数字、下划线、连字符（1~64 位）")
    return text


def current_tenant() -> str:
    return _TENANT.get()


def use_tenant(value: str | None) -> Token:
    return _TENANT.set(normalize_tenant(value))


def reset_tenant(token: Token) -> None:
    _TENANT.reset(token)
