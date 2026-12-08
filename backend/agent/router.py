"""Agent HTTP 入口：诊断、运行记录、用药提案确认。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request

from .. import config
from ..auth import require_user
from ..services import agent_runs as agent_run_service
from ..schemas import AgentRunDetailOut, AgentRunListOut, ProposalListOut, ProposalOut
from ..services import proposals as proposal_service
from .orchestrator import DiagnosisOrchestrator, RecognitionNotFoundError, SeedFailedError
from .planner import NativeToolCallingPlanner, OpenAICompatPlanner
from .schemas import AgentDiagnoseRequest, AgentRunResponse, ProposalDecisionIn
from .tools import build_default_registry

router = APIRouter(prefix="/api/agent", tags=["agent"])


def get_orchestrator() -> DiagnosisOrchestrator:
    planner = None
    registry = build_default_registry()
    if config.AGENT_PLANNER not in ("off", "fallback", "none"):
        if config.AGENT_API_KEY and config.AGENT_BASE_URL:
            if config.AGENT_PLANNER_PROTOCOL == "native":
                planner = NativeToolCallingPlanner(registry)
            else:
                planner = OpenAICompatPlanner()
    return DiagnosisOrchestrator(
        registry,
        planner,
        allow_writes=config.AGENT_ALLOW_WRITES,
        trace_enabled=config.AGENT_TRACE,
    )


@router.post("/diagnose", response_model=AgentRunResponse)
def diagnose(
    payload: AgentDiagnoseRequest,
    request: Request,
    orchestrator: DiagnosisOrchestrator = Depends(get_orchestrator),
) -> AgentRunResponse:
    if not config.AGENT_ENABLED:
        raise HTTPException(503, "Agent 功能未启用")
    try:
        return orchestrator.run(
            payload.recognition_id,
            plot_id=payload.plot_id,
            harvest_date=payload.harvest_date,
            days_to_harvest=payload.days_to_harvest,
            max_steps=payload.max_steps,
            include_trace=payload.include_trace,
            trace_id=getattr(request.state, "request_id", None),
        )
    except RecognitionNotFoundError as exc:
        raise HTTPException(404, str(exc))
    except SeedFailedError as exc:
        raise HTTPException(500, str(exc))


@router.get("/runs", response_model=AgentRunListOut)
def list_runs(limit: int = 50):
    return {"runs": agent_run_service.list_runs(max(1, min(limit, 200)))}


@router.get("/runs/{trace_id}", response_model=AgentRunDetailOut)
def get_run(trace_id: str):
    run = agent_run_service.get_run(trace_id)
    if not run:
        raise HTTPException(404, "运行记录不存在")
    return run


@router.get("/proposals", response_model=ProposalListOut)
def list_proposals(limit: int = 50, status: str | None = None):
    return {"proposals": proposal_service.list_proposals(max(1, min(limit, 200)), status)}


@router.get("/proposals/{proposal_id}", response_model=ProposalOut)
def get_proposal(proposal_id: str):
    proposal = proposal_service.get_proposal(proposal_id)
    if not proposal:
        raise HTTPException(404, "提案不存在")
    return proposal


@router.post("/proposals/{proposal_id}/confirm", response_model=ProposalOut, dependencies=[Depends(require_user)])
def confirm_proposal(proposal_id: str, payload: ProposalDecisionIn | None = None):
    decision = payload or ProposalDecisionIn()
    try:
        return proposal_service.confirm_proposal(
            proposal_id, actor=decision.actor, note=decision.note)
    except proposal_service.ProposalNotFoundError as exc:
        raise HTTPException(404, str(exc))
    except proposal_service.ProposalExpiredError as exc:
        raise HTTPException(409, str(exc))
    except proposal_service.ProposalStateError as exc:
        raise HTTPException(409, str(exc))
    except proposal_service.ProposalBlockedError as exc:
        raise HTTPException(409, str(exc))


@router.post("/proposals/{proposal_id}/reject", response_model=ProposalOut, dependencies=[Depends(require_user)])
def reject_proposal(proposal_id: str, payload: ProposalDecisionIn | None = None):
    decision = payload or ProposalDecisionIn()
    try:
        return proposal_service.reject_proposal(
            proposal_id, actor=decision.actor, note=decision.note)
    except proposal_service.ProposalNotFoundError as exc:
        raise HTTPException(404, str(exc))
    except proposal_service.ProposalStateError as exc:
        raise HTTPException(409, str(exc))
