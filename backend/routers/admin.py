"""管理接口：租户开通/列表。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from ..auth import require_admin
from ..schemas import TenantIn, TenantListOut, TenantOut
from ..services import tenants as tenant_service

router = APIRouter(prefix="/api/admin", tags=["admin"],
                   dependencies=[Depends(require_admin)])


@router.get("/tenants", response_model=TenantListOut)
def list_tenants():
    return {"tenants": tenant_service.list_tenants()}


@router.post("/tenants", response_model=TenantOut)
def create_tenant(payload: TenantIn):
    try:
        return tenant_service.create_tenant(
            payload.tenant_id, seed_demo=payload.seed_demo)
    except tenant_service.TenantExistsError as exc:
        raise HTTPException(409, str(exc))
    except ValueError as exc:
        raise HTTPException(400, str(exc))
