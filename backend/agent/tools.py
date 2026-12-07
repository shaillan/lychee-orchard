"""Agent 工具集合：只读查询 + propose-only 写提案。

工具只做「取数/校验/格式化」，业务规则复用 rules / services / weather；
本周不提供任何直接写库工具。
"""
from __future__ import annotations

from datetime import date, timedelta

from pydantic import BaseModel, ConfigDict, Field

from .. import weather
from ..db import get_conn
from ..rules import build_suggestion
from ..services import knowledge as knowledge_service
from ..services import recognitions as recognition_service
from ..services import safety as safety_service
from .registry import (
    ToolContext,
    ToolExecutionError,
    ToolOutcome,
    ToolRegistry,
)
from .schemas import Citation, ToolSpec


class _ExtraForbid(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RecognitionArgs(_ExtraForbid):
    recognition_id: int = Field(ge=1)
    days_to_harvest: int | None = Field(default=None, ge=0, le=365)


class KnowledgeArgs(_ExtraForbid):
    query: str = Field(min_length=1, max_length=100)
    limit: int = Field(default=3, ge=1, le=5)


class PesticidesArgs(_ExtraForbid):
    pest_class: str = Field(min_length=1, max_length=40)
    days_to_harvest: int | None = Field(default=None, ge=0, le=365)


class SafetyArgs(_ExtraForbid):
    plot_id: int = Field(ge=1)
    harvest_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")


class WeatherArgs(_ExtraForbid):
    plot_id: int | None = Field(default=None, ge=1)


class RecentArgs(_ExtraForbid):
    plot_id: int | None = Field(default=None, ge=1)
    limit: int = Field(default=5, ge=1, le=20)


class ProposalArgs(_ExtraForbid):
    plot_id: int = Field(ge=1)
    pesticide_name: str = Field(min_length=1, max_length=80)
    days_to_harvest: int | None = Field(default=None, ge=0, le=365)
    harvest_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    cas_no: str | None = None
    dosage: str = ""
    dilution: str = ""
    application_method: str = "叶面喷雾"
    operator: str = "果农"


def _today() -> str:
    return date.today().isoformat()


def get_recognition(args: RecognitionArgs, ctx: ToolContext) -> ToolOutcome:
    with get_conn() as conn:
        record = recognition_service.get_recognition(
            conn, args.recognition_id, args.days_to_harvest,
        )
    if not record:
        raise ToolExecutionError("not_found", "识别记录不存在")
    return ToolOutcome(
        data=record,
        citations=[Citation(kind="recognition", ref=str(record["id"]),
                            detail=record.get("detected_class") or "")],
    )


def search_knowledge(args: KnowledgeArgs, ctx: ToolContext) -> ToolOutcome:
    items = knowledge_service.search_knowledge(args.query, args.limit)
    return ToolOutcome(
        data={"query": args.query, "items": items, "count": len(items)},
        citations=[Citation(kind="knowledge", ref=item["name"], detail=item.get("kind") or "")
                   for item in items],
    )


def get_pesticides(args: PesticidesArgs, ctx: ToolContext) -> ToolOutcome:
    suggestion = build_suggestion(args.pest_class, 0.9, args.days_to_harvest)
    pesticides = [
        {
            "name": p.get("name"),
            "cas_no": p.get("cas_no"),
            "safe_interval_days": p.get("safe_interval_days"),
            "dosage_hint": p.get("dosage_hint", ""),
        }
        for p in (suggestion.get("pesticides") or [])
    ]
    return ToolOutcome(
        data={
            "pest_class": suggestion.get("pest_class"),
            "kind": suggestion.get("kind"),
            "risk": suggestion.get("risk"),
            "recommended_action": suggestion.get("recommended_action"),
            "action_reason": suggestion.get("action_reason"),
            "pesticides": pesticides,
            "warnings": suggestion.get("warnings") or [],
        },
        citations=(
            [Citation(kind="knowledge", ref=args.pest_class)]
            + [Citation(kind="pesticide", ref=p["name"]) for p in pesticides if p.get("name")]
        ),
    )


def check_safety_interval(args: SafetyArgs, ctx: ToolContext) -> ToolOutcome:
    try:
        with get_conn() as conn:
            safety_service.require_plot(conn, args.plot_id)
            result = safety_service.check_safety(conn, args.plot_id, args.harvest_date)
    except safety_service.PlotNotFoundError as exc:
        raise ToolExecutionError("not_found", str(exc))
    except safety_service.SafetyDateError as exc:
        raise ToolExecutionError("invalid_args", str(exc))
    last = result.get("last_application") or {}
    compact = {
        "safe": bool(result.get("safe")),
        "remaining_days": int(result.get("remaining_days") or 0),
        "message": result.get("message") or "",
        "last_application": {
            "pesticide_name": last.get("pesticide_name"),
            "apply_time": last.get("apply_time"),
            "safe_interval_days": last.get("safe_interval_days"),
        } if last else None,
    }
    return ToolOutcome(
        data={"plot_id": args.plot_id, "harvest_date": args.harvest_date, **compact},
        citations=[Citation(kind="safety", ref=f"plot:{args.plot_id}:{args.harvest_date}",
                            detail=compact["message"])],
    )


def get_weather_risk(args: WeatherArgs, ctx: ToolContext) -> ToolOutcome:
    risk = weather.get_pest_risk()
    if not risk:
        return ToolOutcome(data={"available": False, "plot_id": args.plot_id,
                                 "reason": "weather_disabled_or_unavailable"})
    compact = {
        "available": True,
        "plot_id": args.plot_id,
        "pest": risk.get("pest"),
        "level": risk.get("level"),
        "date": risk.get("date"),
        "location": risk.get("location"),
        "detail": risk.get("detail"),
    }
    return ToolOutcome(
        data=compact,
        citations=[Citation(kind="weather", ref=str(risk.get("date") or "current"),
                            detail=compact.get("detail") or "")],
    )


def get_recent_recognitions(args: RecentArgs, ctx: ToolContext) -> ToolOutcome:
    with get_conn() as conn:
        rows = recognition_service.list_recent_recognitions(conn, args.plot_id, args.limit)
    return ToolOutcome(
        data={"plot_id": args.plot_id, "items": rows, "count": len(rows)},
        citations=[Citation(kind="recognition", ref=str(r["id"]),
                            detail=r.get("detected_class") or "") for r in rows],
    )


def propose_pesticide_record(args: ProposalArgs, ctx: ToolContext) -> ToolOutcome:
    """校验一条待确认的用药提案；不写数据库。"""
    try:
        with get_conn() as conn:
            safety_service.require_plot(conn, args.plot_id)
            applied = _today()
            known = safety_service.resolve_pesticide(args.pesticide_name, args.cas_no)
            safe_days = int(known["safe_interval_days"])
            earliest = (date.today() + timedelta(days=safe_days)).isoformat()
            harvest_date = args.harvest_date
            if harvest_date is None and args.days_to_harvest is not None:
                harvest_date = (date.today() + timedelta(days=args.days_to_harvest)).isoformat()
            existing = safety_service.check_safety(conn, args.plot_id, harvest_date) if harvest_date else None
    except safety_service.PlotNotFoundError as exc:
        raise ToolExecutionError("not_found", str(exc))
    except safety_service.UnknownPesticideError as exc:
        return ToolOutcome(
            data={"allowed": False, "requires_confirmation": False,
                  "blocked_reason": str(exc), "payload": {}, "preview": {}},
            citations=[],
        )
    except safety_service.SafetyDateError as exc:
        raise ToolExecutionError("invalid_args", str(exc))

    reasons: list[str] = []
    if harvest_date and earliest > harvest_date:
        reasons.append(
            f"安全间隔期 {safe_days} 天，最早 {earliest} 可采，晚于计划采收日 {harvest_date}"
        )
    if existing and not existing.get("safe"):
        reasons.append(existing.get("message") or "地块当前仍在安全间隔期内")
    payload = safety_service.build_pesticide_payload(
        plot_id=args.plot_id,
        pesticide_name=args.pesticide_name,
        cas_no=args.cas_no,
        dosage=args.dosage,
        dilution=args.dilution,
        application_method=args.application_method,
        operator=args.operator,
        apply_time=applied,
        days_to_harvest=args.days_to_harvest,
    )
    allowed = not reasons
    data = {
        "allowed": allowed,
        "requires_confirmation": allowed,
        "blocked_reason": "；".join(reasons) if reasons else None,
        "payload": payload,
        "preview": {
            "safe_interval_days": safe_days,
            "earliest_harvest_date": earliest,
            "warning": payload.get("warning"),
        },
        "safety": existing,
    }
    citations = [
        Citation(kind="pesticide", ref=payload["pesticide_name"]),
        Citation(kind="record", ref="proposal", detail="pending_confirmation"),
    ]
    return ToolOutcome(data=data, citations=citations, requires_confirmation=allowed)


def build_default_registry(overrides: dict | None = None) -> ToolRegistry:
    """注册 7 个工具；overrides 用于测试/评测注入确定性实现。"""
    overrides = overrides or {}
    registry = ToolRegistry()

    def add(spec: ToolSpec, fn):
        registry.register(spec, overrides.get(spec.name, fn))

    add(ToolSpec(
        name="get_recognition",
        description="读取一条识别记录及规则建议摘要；诊断必须先调用它。",
        args_model=RecognitionArgs,
        max_calls=2,
        timeout_s=3.0,
    ), get_recognition)
    add(ToolSpec(
        name="search_knowledge",
        description="按名称、别名、症状、监测要点搜索病虫害知识库。",
        args_model=KnowledgeArgs,
        max_calls=2,
        timeout_s=3.0,
    ), search_knowledge)
    add(ToolSpec(
        name="get_pesticides",
        description="按病虫害类别和距采收天数返回已过滤安全间隔期的登记药剂与规则建议。",
        args_model=PesticidesArgs,
        max_calls=2,
        timeout_s=3.0,
    ), get_pesticides)
    add(ToolSpec(
        name="check_safety_interval",
        description="查询地块在指定采收日是否已过所有用药的安全间隔期。",
        args_model=SafetyArgs,
        max_calls=2,
        timeout_s=3.0,
    ), check_safety_interval)
    add(ToolSpec(
        name="get_weather_risk",
        description="读取当前地区的霜疫霉病天气风险；不可用时返回 available=false。",
        args_model=WeatherArgs,
        max_calls=1,
        timeout_s=5.0,
    ), get_weather_risk)
    add(ToolSpec(
        name="get_recent_recognitions",
        description="读取地块最近的识别记录，用于判断历史趋势；最多 20 条。",
        args_model=RecentArgs,
        max_calls=1,
        timeout_s=3.0,
    ), get_recent_recognitions)
    add(ToolSpec(
        name="propose_pesticide_record",
        description="校验一条用药提案并返回待确认 payload；不会写数据库。",
        args_model=ProposalArgs,
        kind="propose",
        requires_confirmation=True,
        max_calls=1,
        timeout_s=3.0,
    ), propose_pesticide_record)
    return registry
