"""Agent 层的 Pydantic 契约。

设计原则：
- 所有模型输入/输出都可 JSON 序列化，便于写轨迹和做评测；
- planner 只能返回「调用哪个工具」或「最终答案」，不能直接返回药剂对象；
- 最终处置动作由 orchestrator 的安全门决定，不由模型决定。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Action = Literal["pesticide", "operation", "ignore", "none"]
CitationKind = Literal["recognition", "knowledge", "pesticide", "safety", "weather", "record"]
ToolKind = Literal["read", "propose", "write"]


class Citation(BaseModel):
    kind: CitationKind
    ref: str
    detail: str = ""


class ToolError(BaseModel):
    code: Literal[
        "unknown_tool", "invalid_args", "not_found", "conflict",
        "safety_blocked", "timeout", "internal", "write_not_allowed",
        "max_calls_exceeded", "disabled",
    ]
    message: str
    retriable: bool = False
    detail: dict | None = None


class ToolCall(BaseModel):
    call_id: str
    tool: str
    args: dict = Field(default_factory=dict)


class ToolResult(BaseModel):
    call_id: str
    tool: str
    ok: bool
    data: dict | None = None
    error: ToolError | None = None
    citations: list[Citation] = Field(default_factory=list)
    latency_ms: int = 0
    requires_confirmation: bool = False


@dataclass(frozen=True)
class ToolSpec:
    """工具定义；args_model 是 Pydantic 模型，用来生成 JSON schema 和校验入参。"""

    name: str
    description: str
    args_model: type[BaseModel]
    kind: ToolKind = "read"
    requires_confirmation: bool = False
    max_calls: int = 2
    timeout_s: float = 5.0

    def input_schema(self) -> dict:
        return self.args_model.model_json_schema()

    def prompt_spec(self) -> dict:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": self.input_schema(),
            "kind": self.kind,
            "requires_confirmation": self.requires_confirmation,
        }


class PlannerFinal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    summary: str
    recommended_action: Action = "none"
    pest_class: str | None = None
    citations: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class PlannerAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    thought: str = ""
    action: Literal["tool", "final"]
    tool: str | None = None
    args: dict = Field(default_factory=dict)
    answer: PlannerFinal | None = None

    @model_validator(mode="after")
    def _shape(self):
        if self.action == "tool" and not self.tool:
            raise ValueError("action=tool 时必须提供 tool")
        if self.action == "final" and self.answer is None:
            raise ValueError("action=final 时必须提供 answer")
        return self


class Proposal(BaseModel):
    proposal_id: str | None = None
    expires_at: str | None = None
    tool: str
    args: dict = Field(default_factory=dict)
    payload: dict = Field(default_factory=dict)
    preview: dict = Field(default_factory=dict)
    allowed: bool = False
    blocked_reason: str | None = None
    requires_confirmation: bool = True


class AgentAnswer(BaseModel):
    summary: str
    pest_class: str | None = None
    confidence: float | None = None
    recommended_action: Action = "none"
    action_reason: str = ""
    pesticides: list[dict] = Field(default_factory=list)
    safety: dict | None = None
    weather_risk: dict | None = None
    citations: list[Citation] = Field(default_factory=list)
    proposal: Proposal | None = None
    warnings: list[str] = Field(default_factory=list)


class ToolCallSummary(BaseModel):
    tool: str
    ok: bool
    latency_ms: int = 0
    args_summary: str = ""
    requires_confirmation: bool = False


class PlannerMeta(BaseModel):
    mode: Literal["llm", "fallback", "scripted", "native"] = "fallback"
    model: str | None = None
    prompt_version: str | None = None
    llm_calls: int = 0
    repairs: int = 0


class ProposalDecisionIn(BaseModel):
    actor: str = Field(default="果农", min_length=1, max_length=40)
    note: str = Field(default="", max_length=200)


class AgentDiagnoseRequest(BaseModel):
    recognition_id: int = Field(ge=1)
    plot_id: int | None = Field(default=None, ge=1)
    harvest_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    days_to_harvest: int | None = Field(default=None, ge=0, le=365)
    max_steps: int | None = Field(default=None, ge=1, le=5)
    include_trace: bool = False


class AgentRunResponse(BaseModel):
    trace_id: str
    status: Literal["ok", "degraded", "max_steps", "error"]
    fallback_used: bool = False
    fallback_reason: str | None = None
    steps: int = 0
    planner: PlannerMeta = Field(default_factory=PlannerMeta)
    usage: dict = Field(default_factory=dict)
    latency_ms: int = 0
    tool_calls: list[ToolCallSummary] = Field(default_factory=list)
    answer: AgentAnswer
    trace: list[dict] | None = None
