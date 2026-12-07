"""批次、冷链、农残与溯源路由。"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from ..schemas import BatchEventIn, BatchIn, ResidueTestIn
from ..services import batches as batch_service
from ..services import plots as plot_service
from ..services.safety import SafetyDateError

router = APIRouter(tags=["batches"])


@router.post("/api/batches")
def create_batch(payload: BatchIn):
    try:
        return batch_service.create_batch(payload)
    except plot_service.PlotNotFoundError as exc:
        raise HTTPException(404, str(exc))


@router.get("/api/batches")
def list_batches():
    return batch_service.list_batches()


@router.post("/api/batches/{batch_no}/cold-chain")
def record_cold_chain(batch_no: str, payload: BatchEventIn):
    """登记采后冷链节点：precool → ship → arrive，顺序递增、不可重复。"""
    return batch_service.record_cold_chain(batch_no, payload)


@router.post("/api/batches/{batch_no}/residue-tests")
def add_residue_test(batch_no: str, payload: ResidueTestIn):
    """录入农残快检：写检测记录 + 存证；不合格会把已放行批次改为拦截。"""
    return batch_service.add_residue_test(batch_no, payload)


@router.get("/api/batches/{batch_no}/residue-tests")
def list_residue_tests(batch_no: str):
    return batch_service.list_residue_tests(batch_no)


@router.get("/api/trace/{code}")
def get_trace(code: str):
    try:
        return batch_service.get_trace(code)
    except plot_service.PlotNotFoundError as exc:
        raise HTTPException(404, str(exc))
    except SafetyDateError as exc:
        raise HTTPException(400, str(exc))


@router.get("/api/trace-verify")
def trace_verify():
    return batch_service.trace_verify()
