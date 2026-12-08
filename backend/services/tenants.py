"""租户开通与列表（管理员接口使用）。"""
from __future__ import annotations

from .. import pg, tenancy
from ..db import DB_PATH, init_db, tenant_db_path
from ..seed import seed_if_empty
from . import audit


class TenantExistsError(RuntimeError):
    pass


def list_tenants() -> list[dict]:
    if pg.is_postgres():
        tenants = [{"tenant_id": tenancy.DEFAULT_TENANT, "db": "schema:public",
                    "is_default": True}]
        for schema in pg.list_schemas():
            tenants.append({
                "tenant_id": schema.removeprefix("tenant_"),
                "db": f"schema:{schema}",
                "is_default": False,
            })
        return tenants
    tenants = [{"tenant_id": tenancy.DEFAULT_TENANT, "db": str(DB_PATH),
                "is_default": True}]
    folder = DB_PATH.parent / "tenants"
    if folder.exists():
        for path in sorted(folder.glob("*.db")):
            tenants.append({
                "tenant_id": path.stem,
                "db": str(path),
                "is_default": False,
            })
    return tenants


def create_tenant(tenant_id: str, *, seed_demo: bool = False) -> dict:
    name = tenancy.normalize_tenant(tenant_id)
    if name == tenancy.DEFAULT_TENANT:
        raise TenantExistsError("default 租户已存在")
    if pg.is_postgres():
        if pg.schema_exists(name):
            raise TenantExistsError(f"租户 {name} 已存在")
        init_db(name)
        if seed_demo:
            token = tenancy.use_tenant(name)
            try:
                seed_if_empty()
            finally:
                tenancy.reset_tenant(token)
        return {"tenant_id": name, "db": f"schema:{pg.schema_name(name)}",
                "is_default": False, "seeded": seed_demo}
    path = tenant_db_path(name)
    if path.exists() and path.stat().st_size > 0:
        raise TenantExistsError(f"租户 {name} 已存在")
    init_db(name)
    if seed_demo:
        token = tenancy.use_tenant(name)
        try:
            seed_if_empty()
        finally:
            tenancy.reset_tenant(token)
    audit.write("tenant_create", actor="admin", target=name,
                detail=f"seeded={seed_demo}")
    return {"tenant_id": name, "db": str(path), "is_default": False,
            "seeded": seed_demo}
