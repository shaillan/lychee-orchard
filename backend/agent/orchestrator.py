"""受控诊断编排器。

模型只负责「选工具/写解释」；处置动作、安全间隔期、低置信度、
引用有效性都由这里的代码决定。任何不确定情况都回退到规则引擎。
"""
from __future__ import annotations

import json
import time
from datetime import date, timedelta

from .. import config
from ..rules import LOW_CONFIDENCE, build_suggestion
from ..services import agent_runs as agent_run_service
from ..services import proposals as proposal_service
from ..services import safety as safety_service
from .planner import PlannerError, PlannerProtocolError, parse_action
from .prompts import (
    PROMPT_VERSION,
    build_system_prompt,
    build_user_message,
    format_observation,
    repair_message,
)
from .registry import ToolContext, ToolRegistry
from .schemas import (
    AgentAnswer,
    AgentRunResponse,
    Citation,
    PlannerAction,
    PlannerMeta,
    Proposal,
    ToolCall,
    ToolCallSummary,
    ToolResult,
)
from .trace import TraceWriter


class RecognitionNotFoundError(LookupError):
    pass


class SeedFailedError(RuntimeError):
    pass


def _trim_messages(messages: list[dict], limit: int) -> list[dict]:
    """JSON-action 模式下保留 system + 首个 user + 最近几轮，避免上下文无限增长。"""
    size = sum(len(str(m.get("content") or "")) for m in messages)
    if size <= limit or len(messages) <= 6:
        return messages
    return messages[:2] + [
        {"role": "user", "content": "（较早的工具结果已省略，请基于最近结果继续。）"}
    ] + messages[-4:]


def _args_summary(args: dict) -> str:
    text = json.dumps(args or {}, ensure_ascii=False, default=str)
    return text if len(text) <= 180 else text[:180] + "…"


def _citation_key(c: Citation) -> str:
    return f"{c.kind}:{c.ref}"


class DiagnosisOrchestrator:
    def __init__(
        self,
        registry: ToolRegistry,
        planner=None,
        *,
        max_steps: int | None = None,
        max_total_tool_calls: int | None = None,
        allow_writes: bool = False,
        trace_enabled: bool | None = None,
    ) -> None:
        self.registry = registry
        self.planner = planner
        self.max_steps = max_steps or config.AGENT_MAX_STEPS
        self.max_total_tool_calls = max_total_tool_calls or config.AGENT_MAX_TOOL_CALLS
        self.allow_writes = allow_writes
        self.trace_enabled = trace_enabled

    def run(
        self,
        recognition_id: int,
        *,
        plot_id: int | None = None,
        harvest_date: str | None = None,
        days_to_harvest: int | None = None,
        max_steps: int | None = None,
        include_trace: bool = False,
        trace_id: str | None = None,
    ) -> AgentRunResponse:
        started = time.perf_counter()
        trace = TraceWriter(trace_id=trace_id, enabled=self.trace_enabled)
        trace.event("run_start", args={
            "recognition_id": recognition_id, "plot_id": plot_id,
            "harvest_date": harvest_date, "days_to_harvest": days_to_harvest,
        }, extra={"prompt_version": PROMPT_VERSION})
        ctx = ToolContext(
            trace_id=trace.trace_id,
            allow_writes=self.allow_writes,
            max_total_calls=self.max_total_tool_calls,
        )
        calls: list[ToolCallSummary] = []
        citations: list[Citation] = []
        usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
        steps = 0
        repairs = 0
        llm_calls = 0
        planner_mode = getattr(self.planner, "mode", "fallback") if self.planner else "fallback"

        # step 0：强制从真实识别记录开始，planner 不能凭空编一条。
        seed_call = ToolCall(call_id="seed", tool="get_recognition",
                             args={"recognition_id": recognition_id,
                                   "days_to_harvest": days_to_harvest})
        seed = self._execute(seed_call, ctx, trace, calls, citations, step=0)
        if not seed.ok:
            if seed.error and seed.error.code == "not_found":
                raise RecognitionNotFoundError("识别记录不存在")
            raise SeedFailedError(seed.error.message if seed.error else "读取识别记录失败")
        record = seed.data or {}
        effective_class = record.get("actual_class") or record.get("detected_class") or "无法判断"
        confidence = float(record.get("confidence") or 0.0)
        status = record.get("status") or "pending"
        plot_id = plot_id or record.get("plot_id")
        if harvest_date is None and days_to_harvest is not None:
            harvest_date = (date.today() + timedelta(days=days_to_harvest)).isoformat()
        warnings: list[str] = []
        if record.get("actual_class"):
            # 人工纠错是比模型置信度更高优先级的证据
            confidence = 1.0
            warnings.append("该记录已人工纠正类别，置信度按人工确认处理。")
        if status != "pending":
            warnings.append("该识别记录已处置，本次只做解释，不允许生成新的写提案。")

        if not self.planner or config.AGENT_PLANNER in ("off", "fallback", "none"):
            return self._fallback(
                trace, calls, record, effective_class, confidence, plot_id, harvest_date,
                days_to_harvest, warnings, "planner_not_configured", started, include_trace,
            )

        messages = [
            {"role": "system", "content": build_system_prompt(self.registry, self.max_steps)},
            {"role": "user", "content": build_user_message(
                record, plot_id=plot_id, harvest_date=harvest_date,
                days_to_harvest=days_to_harvest,
            )},
        ]
        last_pesticides: dict | None = None
        last_safety: dict | None = None
        last_weather: dict | None = None
        proposal_done: Proposal | None = None
        consecutive_errors = 0
        limit = max_steps or self.max_steps

        while steps < limit:
            if config.AGENT_PLANNER_PROTOCOL != "native":
                messages = _trim_messages(messages, config.AGENT_MAX_CONTEXT_CHARS)
            try:
                reply = self.planner.complete(messages, timeout=config.AGENT_TIMEOUT)
            except PlannerError:
                return self._fallback(
                    trace, calls, record, effective_class, confidence, plot_id, harvest_date,
                    days_to_harvest, warnings, "planner_unavailable", started, include_trace,
                    usage=usage, llm_calls=llm_calls,
                )
            llm_calls += 1
            _add_usage(usage, reply.usage)
            trace.event("planner", step=steps + 1, latency_ms=reply.latency_ms,
                        tokens=reply.usage, result={"model": reply.model})
            try:
                if reply.finish_reason == "length":
                    raise PlannerProtocolError("模型输出被截断")
                action = parse_action(reply.content)
            except PlannerProtocolError as exc:
                if repairs < config.AGENT_REPAIR_ATTEMPTS:
                    repairs += 1
                    trace.event("planner_invalid", step=steps + 1, error=str(exc))
                    messages.append({"role": "assistant", "content": reply.content})
                    messages.append({"role": "user", "content": repair_message(str(exc))})
                    continue
                return self._fallback(
                    trace, calls, record, effective_class, confidence, plot_id, harvest_date,
                    days_to_harvest, warnings, "planner_protocol_error", started, include_trace,
                    usage=usage, llm_calls=llm_calls, repairs=repairs,
                )

            if action.action == "final":
                return self._finalize(
                    action, trace, calls, citations, record, effective_class, confidence,
                    plot_id, harvest_date, days_to_harvest, warnings, last_pesticides,
                    last_safety, last_weather, proposal_done, started, include_trace,
                    usage, llm_calls, repairs, steps, planner_mode, ctx,
                )

            steps += 1
            messages.append(reply.assistant_message or {"role": "assistant", "content": reply.content})
            call = ToolCall(call_id=f"s{steps}", tool=action.tool or "", args=action.args or {})
            result = self._execute(call, ctx, trace, calls, citations, step=steps)
            observation = "工具结果：\n" + format_observation(result)
            if reply.tool_call_id:
                messages.append({"role": "tool", "tool_call_id": reply.tool_call_id,
                                 "content": observation})
            else:
                messages.append({"role": "user", "content": observation})
            if result.ok:
                consecutive_errors = 0
                data = result.data or {}
                if result.tool == "get_pesticides":
                    last_pesticides = data
                elif result.tool == "check_safety_interval":
                    last_safety = data
                elif result.tool == "get_weather_risk":
                    last_weather = data
                elif result.tool == "propose_pesticide_record":
                    if data.get("safety"):
                        last_safety = data["safety"]
                    proposal_done = Proposal(
                        tool=result.tool,
                        args=call.args,
                        payload=data.get("payload") or {},
                        preview=data.get("preview") or {},
                        allowed=bool(data.get("allowed")),
                        blocked_reason=data.get("blocked_reason"),
                        requires_confirmation=bool(data.get("requires_confirmation")),
                    )
                    if data.get("allowed") and status != "pending":
                        proposal_done.allowed = False
                        proposal_done.requires_confirmation = False
                        proposal_done.blocked_reason = "识别记录已处置，不能再生成写提案"
                    if proposal_done.allowed and confidence < LOW_CONFIDENCE:
                        proposal_done.allowed = False
                        proposal_done.requires_confirmation = False
                        proposal_done.blocked_reason = "识别置信度偏低，需人工复核后再决定是否用药"
                    if proposal_done.allowed:
                        trace.event("proposal", step=steps, tool=result.tool,
                                    result={"allowed": True})
                        return self._proposal_response(
                            proposal_done, record, effective_class, confidence, last_safety,
                            last_weather, warnings, citations, calls, trace, started,
                            usage, llm_calls, repairs, steps, planner_mode, include_trace,
                        )
            else:
                consecutive_errors += 1
                if consecutive_errors >= config.AGENT_MAX_CONSECUTIVE_ERRORS:
                    return self._fallback(
                        trace, calls, record, effective_class, confidence, plot_id,
                        harvest_date, days_to_harvest, warnings, "tool_error_budget",
                        started, include_trace, usage=usage, llm_calls=llm_calls,
                        repairs=repairs,
                    )

        return self._fallback(
            trace, calls, record, effective_class, confidence, plot_id, harvest_date,
            days_to_harvest, warnings, "max_steps", started, include_trace,
            usage=usage, llm_calls=llm_calls, repairs=repairs, status="max_steps",
        )

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------
    def _execute(self, call: ToolCall, ctx: ToolContext, trace: TraceWriter,
                 calls: list[ToolCallSummary], citations: list[Citation],
                 step: int) -> ToolResult:
        result = self.registry.execute(call, ctx)
        calls.append(ToolCallSummary(
            tool=result.tool, ok=result.ok, latency_ms=result.latency_ms,
            args_summary=_args_summary(call.args),
            requires_confirmation=result.requires_confirmation,
        ))
        for c in result.citations:
            if all(_citation_key(c) != _citation_key(x) for x in citations):
                citations.append(c)
        trace.event("tool", step=step, tool=result.tool, args=call.args,
                    result={"ok": result.ok, "error": result.error.model_dump() if result.error else None},
                    latency_ms=result.latency_ms)
        return result

    def _finalize(
        self, action: PlannerAction, trace: TraceWriter, calls: list[ToolCallSummary],
        citations: list[Citation], record: dict, effective_class: str, confidence: float,
        plot_id: int | None, harvest_date: str | None, days: int | None,
        warnings: list[str], last_pesticides: dict | None, last_safety: dict | None,
        last_weather: dict | None, proposal: Proposal | None, started: float,
        include_trace: bool, usage: dict, llm_calls: int, repairs: int, steps: int,
        planner_mode: str, ctx: ToolContext,
    ) -> AgentRunResponse:
        final = action.answer
        assert final is not None
        suggestion = build_suggestion(effective_class, confidence, days)
        all_warnings = list(warnings) + list(suggestion.get("warnings") or []) + list(final.warnings or [])
        if final.pest_class and final.pest_class != effective_class:
            all_warnings.append(
                f"规划器给出的类别「{final.pest_class}」与识别记录不一致，以识别记录「{effective_class}」为准。"
            )
        if final.recommended_action == "pesticide":
            if not last_pesticides or last_pesticides.get("pest_class") != effective_class:
                result = self._execute(
                    ToolCall(call_id="gate_pesticides", tool="get_pesticides",
                             args={"pest_class": effective_class,
                                   "days_to_harvest": days}),
                    ctx, trace, calls, citations, step=steps + 1,
                )
                if result.ok:
                    last_pesticides = result.data or {}
            if plot_id and harvest_date and last_safety is None:
                result = self._execute(
                    ToolCall(call_id="gate_safety", tool="check_safety_interval",
                             args={"plot_id": plot_id, "harvest_date": harvest_date}),
                    ctx, trace, calls, citations, step=steps + 1,
                )
                if result.ok:
                    last_safety = result.data or {}
            action_name = "pesticide"
            pesticides = (last_pesticides or {}).get("pesticides") or []
            if not pesticides:
                action_name = "operation" if suggestion.get("non_chemical") else "none"
                all_warnings.append("没有可用的登记药剂证据，已降级为非化学处置。")
            elif confidence < LOW_CONFIDENCE:
                action_name = "none"
                pesticides = []
                all_warnings.append("识别置信度低于自动处置阈值，已取消用药建议。")
            elif last_safety and not last_safety.get("safe"):
                action_name = "operation" if suggestion.get("non_chemical") else "none"
                pesticides = []
                all_warnings.append("地块仍在安全间隔期，已取消用药建议。")
            if record.get("status") and record.get("status") != "pending":
                action_name = "none"
                pesticides = []
                all_warnings.append("识别记录已处置，不再生成新的处置建议。")
        else:
            action_name = final.recommended_action
            pesticides = []

        summary_text = final.summary or suggestion.get("text") or ""
        if (final.pest_class and final.pest_class != effective_class) or action_name != final.recommended_action:
            # 模型解释与代码门控不一致时，以规则引擎的可执行建议为准
            summary_text = suggestion.get("text") or summary_text

        proposal_out = proposal if proposal and proposal.allowed else None
        if proposal and not proposal.allowed:
            all_warnings.append("用药提案被拦截：" + (proposal.blocked_reason or "未通过校验"))

        final_citations = _validate_citations(final.citations, citations, all_warnings)
        answer = AgentAnswer(
            summary=summary_text,
            pest_class=effective_class,
            confidence=confidence,
            recommended_action=action_name,
            action_reason=suggestion.get("action_reason") or "",
            pesticides=pesticides if action_name == "pesticide" else [],
            safety=last_safety,
            weather_risk=last_weather,
            citations=final_citations or citations,
            proposal=proposal_out,
            warnings=_dedupe(all_warnings),
        )
        trace.event("final", step=steps, result={"action": action_name, "pest_class": effective_class})
        return self._response(
            trace, record, answer, calls, usage, llm_calls, repairs, steps,
            planner_mode, started, include_trace, status="ok",
        )

    def _proposal_response(
        self, proposal: Proposal, record: dict, effective_class: str, confidence: float,
        last_safety: dict | None, last_weather: dict | None, warnings: list[str],
        citations: list[Citation], calls: list[ToolCallSummary], trace: TraceWriter,
        started: float, usage: dict, llm_calls: int, repairs: int, steps: int,
        planner_mode: str, include_trace: bool,
    ) -> AgentRunResponse:
        harvest_date = proposal.args.get("harvest_date")
        if not harvest_date and proposal.args.get("days_to_harvest") is not None:
            harvest_date = (
                date.today() + timedelta(days=int(proposal.args["days_to_harvest"]))
            ).isoformat()
        try:
            persisted = proposal_service.create_proposal(
                trace_id=trace.trace_id,
                recognition_id=record.get("id"),
                plot_id=int(proposal.payload.get("plot_id") or record.get("plot_id") or 0),
                payload=proposal.payload,
                preview=proposal.preview,
                args=proposal.args,
                harvest_date=harvest_date,
            )
            proposal.proposal_id = persisted["proposal_id"]
            proposal.expires_at = persisted["expires_at"]
        except Exception:
            # 提案已经生成，但保存失败时仍返回内容；用户需重新诊断才能确认。
            warnings.append("提案保存失败，暂时无法在线确认，请重新诊断生成新提案。")

        answer = AgentAnswer(
            summary=(
                f"已生成用药提案：{proposal.payload.get('pesticide_name')}，"
                f"安全间隔期 {proposal.payload.get('safe_interval_days')} 天；等待用户确认后才会写台账。"
            ),
            pest_class=effective_class,
            confidence=confidence,
            recommended_action="pesticide",
            action_reason="提案已通过登记库与安全间隔期校验，等待人工确认。",
            pesticides=[{
                "name": proposal.payload.get("pesticide_name"),
                "cas_no": proposal.payload.get("cas_no"),
                "safe_interval_days": proposal.payload.get("safe_interval_days"),
            }],
            safety=last_safety,
            weather_risk=last_weather,
            citations=citations,
            proposal=proposal,
            warnings=_dedupe(warnings),
        )
        return self._response(
            trace, record, answer, calls, usage, llm_calls, repairs, steps,
            planner_mode, started, include_trace, status="ok",
        )

    def _fallback(
        self, trace: TraceWriter, calls: list[ToolCallSummary], record: dict,
        effective_class: str, confidence: float, plot_id: int | None,
        harvest_date: str | None, days: int | None, warnings: list[str],
        reason: str, started: float, include_trace: bool, *,
        usage: dict | None = None, llm_calls: int = 0, repairs: int = 0,
        status: str = "degraded",
    ) -> AgentRunResponse:
        suggestion = build_suggestion(effective_class, confidence, days)
        action_name = suggestion.get("recommended_action") or "none"
        pesticides = suggestion.get("pesticides") or []
        safety = None
        all_warnings = list(warnings) + list(suggestion.get("warnings") or [])
        if plot_id and harvest_date:
            try:
                from ..db import get_conn
                with get_conn() as conn:
                    safety = safety_service.check_safety(conn, plot_id, harvest_date)
                if not safety.get("safe") and action_name == "pesticide":
                    action_name = "operation" if suggestion.get("non_chemical") else "none"
                    pesticides = []
                    all_warnings.append("地块仍在安全间隔期，已取消用药建议。")
            except Exception:
                safety = None
        if confidence < LOW_CONFIDENCE and action_name == "pesticide":
            action_name = "none"
            pesticides = []
            all_warnings.append("识别置信度低于自动处置阈值，已取消用药建议。")
        citations: list[Citation] = [Citation(
            kind="recognition", ref=str(record.get("id")),
            detail=record.get("detected_class") or "",
        )]
        if effective_class:
            citations.append(Citation(kind="knowledge", ref=effective_class))
        if safety:
            citations.append(Citation(
                kind="safety", ref=f"plot:{plot_id}:{harvest_date}",
                detail=safety.get("message") or "",
            ))
        answer = AgentAnswer(
            summary=suggestion.get("text") or suggestion.get("action_reason") or "无法生成建议，请人工复核。",
            pest_class=effective_class,
            confidence=confidence,
            recommended_action=action_name,
            action_reason=suggestion.get("action_reason") or "",
            pesticides=pesticides if action_name == "pesticide" else [],
            safety=safety,
            weather_risk=None,
            citations=citations,
            proposal=None,
            warnings=_dedupe(all_warnings),
        )
        trace.event("fallback", result={"reason": reason, "action": action_name})
        return self._response(
            trace, record, answer, calls, usage or {}, llm_calls, repairs, 0,
            "fallback", started, include_trace, status=status, fallback_reason=reason,
        )

    def _response(
        self, trace: TraceWriter, record: dict, answer: AgentAnswer,
        calls: list[ToolCallSummary], usage: dict, llm_calls: int, repairs: int,
        steps: int, planner_mode: str, started: float, include_trace: bool, *,
        status: str = "ok", fallback_reason: str | None = None,
    ) -> AgentRunResponse:
        response = AgentRunResponse(
            trace_id=trace.trace_id,
            status=status,
            fallback_used=status != "ok",
            fallback_reason=fallback_reason,
            steps=steps,
            planner=PlannerMeta(
                mode=planner_mode if planner_mode in ("llm", "native", "scripted", "fallback") else "fallback",
                model=None,
                prompt_version=PROMPT_VERSION,
                llm_calls=llm_calls,
                repairs=repairs,
            ),
            usage=usage,
            latency_ms=round((time.perf_counter() - started) * 1000),
            tool_calls=calls,
            answer=answer,
            trace=trace.events if include_trace else None,
        )
        agent_run_service.save_run(
            response, trace.events,
            recognition_id=record.get("id"), plot_id=record.get("plot_id"),
        )
        return response


def _add_usage(total: dict, usage: dict | None) -> None:
    for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
        total[key] = int(total.get(key) or 0) + int((usage or {}).get(key) or 0)


def _dedupe(items: list[str]) -> list[str]:
    seen = set()
    out = []
    for item in items:
        text = str(item or "").strip()
        if text and text not in seen:
            seen.add(text)
            out.append(text)
    return out


def _validate_citations(requested: list[str], available: list[Citation], warnings: list[str]) -> list[Citation]:
    if not requested:
        return []
    by_key = {_citation_key(c): c for c in available}
    by_ref = {c.ref: c for c in available}
    out: list[Citation] = []
    for raw in requested:
        text = str(raw or "").strip()
        hit = by_key.get(text) or by_ref.get(text)
        if hit:
            if all(_citation_key(hit) != _citation_key(x) for x in out):
                out.append(hit)
        else:
            warnings.append(f"忽略未经验证的引用：{text}")
    return out
