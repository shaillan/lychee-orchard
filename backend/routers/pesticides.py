"""用药台账路由。"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Response

from ..pagination import next_cursor
from ..schemas import (JsonObject, OperationOut, PesticideOut, PesticideRecordIn,
                       PesticideRecordOut, VoidIn)
from ..services import pesticides as pesticide_service
from ..services import plots as plot_service
from ..services.safety import SafetyDateError, UnknownPesticideError

router = APIRouter(tags=["pesticides"])


@router.get("/api/pesticides", response_model=list[PesticideOut])
def list_pesticides():
    return pesticide_service.list_pesticides()


@router.get("/api/pesticide-records", response_model=list[PesticideRecordOut])
def list_pesticide_records(response: Response, plot_id: int | None = None,
                           limit: int = Query(100, le=500),
                           before_id: int | None = Query(None, ge=1)):
    rows = pesticide_service.list_records(plot_id, limit, before_id)
    cursor = next_cursor(rows, limit)
    if cursor:
        response.headers["X-Next-Cursor"] = cursor
    return rows


@router.post("/api/pesticide-records", response_model=PesticideRecordOut)
def create_pesticide_record(payload: PesticideRecordIn):
    try:
        return pesticide_service.create_record(payload)
    except plot_service.PlotNotFoundError as exc:
        raise HTTPException(404, str(exc))
    except UnknownPesticideError as exc:
        raise HTTPException(400, str(exc))


@router.post("/api/operations/{record_id}/void", response_model=OperationOut)
def void_operation(record_id: int, payload: VoidIn):
    try:
        return pesticide_service.void_record("farm_operations", record_id, payload)
    except pesticide_service.RecordNotFoundError as exc:
        raise HTTPException(404, str(exc))
    except pesticide_service.RecordAlreadyVoidedError as exc:
        raise HTTPException(409, str(exc))


@router.post("/api/pesticide-records/{record_id}/void", response_model=PesticideRecordOut)
def void_pesticide_record(record_id: int, payload: VoidIn):
    try:
        return pesticide_service.void_record("pesticide_records", record_id, payload)
    except pesticide_service.RecordNotFoundError as exc:
        raise HTTPException(404, str(exc))
    except pesticide_service.RecordAlreadyVoidedError as exc:
        raise HTTPException(409, str(exc))


@router.get("/api/plots/{plot_id}/safety-status", response_model=JsonObject)
def safety_status(plot_id: int, harvest_date: str | None = None):
    try:
        return pesticide_service.safety_status(plot_id, harvest_date)
    except plot_service.PlotNotFoundError as exc:
        raise HTTPException(404, str(exc))
    except SafetyDateError as exc:
        raise HTTPException(400, str(exc))
