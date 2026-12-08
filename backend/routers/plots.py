"""地块档案与农事记录路由。"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Response

from ..pagination import next_cursor
from ..schemas import (MaturityCheckIn, MaturityCheckOut, OperationIn, OperationOut,
                       PlotIn, PlotOut)
from ..services import plots as plot_service

router = APIRouter(tags=["plots"])


@router.get("/api/plots", response_model=list[PlotOut])
def list_plots():
    return plot_service.list_plots()


@router.get("/api/plots/{plot_id}", response_model=PlotOut)
def get_plot(plot_id: int):
    try:
        return plot_service.get_plot(plot_id)
    except plot_service.PlotNotFoundError as exc:
        raise HTTPException(404, str(exc))


@router.post("/api/plots", response_model=PlotOut)
def create_plot(payload: PlotIn):
    try:
        return plot_service.create_plot(payload)
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@router.post("/api/plots/{plot_id}/maturity-check", response_model=MaturityCheckOut)
def add_maturity_check(plot_id: int, payload: MaturityCheckIn):
    """拍照佐证：把一次人工成熟度观察写成农事记录，供地块档案回看。"""
    try:
        return plot_service.add_maturity_check(plot_id, payload)
    except plot_service.PlotNotFoundError as exc:
        raise HTTPException(404, str(exc))


@router.get("/api/operations", response_model=list[OperationOut])
def list_operations(response: Response, plot_id: int | None = None,
                    limit: int = Query(50, le=500),
                    before_id: int | None = Query(None, ge=1)):
    rows = plot_service.list_operations(plot_id, limit, before_id)
    cursor = next_cursor(rows, limit)
    if cursor:
        response.headers["X-Next-Cursor"] = cursor
    return rows


@router.post("/api/operations", response_model=OperationOut)
def create_operation(payload: OperationIn):
    try:
        return plot_service.create_operation(payload)
    except plot_service.PlotNotFoundError as exc:
        raise HTTPException(404, str(exc))
