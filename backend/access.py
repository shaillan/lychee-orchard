"""用户级数据归属与权限判断。

租户数据库负责隔离不同果园；这个模块负责同一个租户内：
- admin / local：看全部地块；
- farmer：看 owner_id = 自己 user_id 的地块；
- technician：看被 plot_assignments 授权的地块，同时也能看自己拥有的地块。
"""
from __future__ import annotations

from contextvars import ContextVar

_DEFAULT = {"tenant": "default", "user_id": None, "username": "", "role": "local"}
_IDENTITY: ContextVar[dict] = ContextVar("identity", default=_DEFAULT)

_ADMIN_ROLES = {"admin", "local"}


def set_identity(identity: dict | None):
    return _IDENTITY.set({**_DEFAULT, **(identity or {})})


def reset_identity(token) -> None:
    _IDENTITY.reset(token)


def current() -> dict:
    return _IDENTITY.get()


def is_admin() -> bool:
    return str(current().get("role") or "") in _ADMIN_ROLES


def user_id() -> int | None:
    try:
        value = current().get("user_id")
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def plot_scope(alias: str = "p") -> tuple[str, list]:
    """用于 plots 表的过滤条件。"""
    if is_admin():
        return "1=1", []
    uid = user_id()
    if uid is None:
        return "1=0", []
    return (
        f"({alias}.owner_id=? OR {alias}.id IN "
        "(SELECT plot_id FROM plot_assignments WHERE user_id=?))",
        [uid, uid],
    )


def child_scope(column: str = "plot_id") -> tuple[str, list]:
    """用于带 plot_id 的业务表。"""
    if is_admin():
        return "1=1", []
    uid = user_id()
    if uid is None:
        return "1=0", []
    return (
        f"({column} IN (SELECT id FROM plots WHERE owner_id=?) OR "
        f"{column} IN (SELECT plot_id FROM plot_assignments WHERE user_id=?))",
        [uid, uid],
    )


def recognition_scope(column: str = "recognition_id") -> tuple[str, list]:
    if is_admin():
        return "1=1", []
    uid = user_id()
    if uid is None:
        return "1=0", []
    return (
        f"{column} IN (SELECT r.id FROM recognitions r "
        "JOIN plots p ON p.id=r.plot_id WHERE p.owner_id=? OR "
        "p.id IN (SELECT plot_id FROM plot_assignments WHERE user_id=?))",
        [uid, uid],
    )


def can_access_plot(conn, plot_id: int) -> bool:
    if is_admin():
        return True
    uid = user_id()
    if uid is None:
        return False
    row = conn.execute(
        "SELECT 1 FROM plots p WHERE p.id=? AND (p.owner_id=? OR p.id IN "
        "(SELECT plot_id FROM plot_assignments WHERE user_id=?))",
        (plot_id, uid, uid),
    ).fetchone()
    return row is not None
