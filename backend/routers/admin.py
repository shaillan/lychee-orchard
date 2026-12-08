"""管理接口：租户开通/列表。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from ..auth import require_admin
from ..schemas import (AdminPlotOut, JsonList, JsonObject, PlotAssignIn, PlotTransferIn,
                       TenantIn, TenantListOut, TenantOut, UserOut)
from ..services import audit as audit_service
from ..services import plots as plot_service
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


@router.get("/users", response_model=list[UserOut])
def list_users():
    return plot_service.list_users()


@router.get("/plots", response_model=list[AdminPlotOut])
def list_plots():
    return plot_service.list_admin_plots()


@router.post("/plots/{plot_id}/assign", response_model=JsonObject)
def assign_plot(plot_id: int, payload: PlotAssignIn):
    try:
        return plot_service.assign_plot(plot_id, payload.user_id)
    except plot_service.PlotNotFoundError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@router.delete("/plots/{plot_id}/assign/{user_id}", response_model=JsonObject)
def unassign_plot(plot_id: int, user_id: int):
    try:
        return plot_service.unassign_plot(plot_id, user_id)
    except plot_service.PlotNotFoundError as exc:
        raise HTTPException(404, str(exc))


@router.post("/plots/{plot_id}/transfer", response_model=JsonObject)
def transfer_plot(plot_id: int, payload: PlotTransferIn):
    try:
        return plot_service.transfer_plot(plot_id, payload.user_id)
    except plot_service.PlotNotFoundError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@router.get("/audit", response_model=JsonList)
def list_audit(limit: int = 100):
    return audit_service.recent(limit)
