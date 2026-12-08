"""工具注册表：参数校验、权限、超时、调用次数和统一错误信封。"""
from __future__ import annotations

import contextvars
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from dataclasses import dataclass, field
from typing import Callable

from pydantic import BaseModel, ValidationError

from .. import tracing
from .schemas import Citation, ToolCall, ToolError, ToolResult, ToolSpec


class ToolExecutionError(RuntimeError):
    """工具业务错误；registry 会把它转成 ToolResult.error。"""

    def __init__(self, code: str, message: str, *, retriable: bool = False, detail: dict | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.retriable = retriable
        self.detail = detail


@dataclass
class ToolContext:
    trace_id: str
    allow_writes: bool = False
    call_counts: Counter = field(default_factory=Counter)
    max_total_calls: int = 8


@dataclass
class ToolOutcome:
    data: dict
    citations: list[Citation] = field(default_factory=list)
    requires_confirmation: bool = False


ToolFn = Callable[[BaseModel, ToolContext], ToolOutcome]

# 工具调用共用线程池，避免每次执行都新建/销毁线程。
_TOOL_EXECUTOR = ThreadPoolExecutor(max_workers=4, thread_name_prefix="agent-tool")


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, tuple[ToolSpec, ToolFn]] = {}

    def register(self, spec: ToolSpec, fn: ToolFn) -> None:
        if spec.name in self._tools:
            raise ValueError(f"工具重复注册：{spec.name}")
        self._tools[spec.name] = (spec, fn)

    def get(self, name: str) -> tuple[ToolSpec, ToolFn] | None:
        return self._tools.get(name)

    def specs(self) -> list[ToolSpec]:
        return [spec for spec, _ in self._tools.values()]

    def prompt_specs(self) -> list[dict]:
        return [spec.prompt_spec() for spec, _ in self._tools.values()]

    def _error(self, call: ToolCall, code: str, message: str, *, retriable: bool = False,
               detail: dict | None = None, latency_ms: int = 0) -> ToolResult:
        return ToolResult(
            call_id=call.call_id,
            tool=call.tool,
            ok=False,
            error=ToolError(code=code, message=message, retriable=retriable, detail=detail),
            latency_ms=latency_ms,
        )

    def execute(self, call: ToolCall, ctx: ToolContext) -> ToolResult:
        if ctx.call_counts.total() >= ctx.max_total_calls:
            return self._error(call, "max_calls_exceeded", "本次运行的工具调用次数已用完")
        found = self.get(call.tool)
        if not found:
            return self._error(call, "unknown_tool", f"未知工具：{call.tool}", retriable=True)
        spec, fn = found
        if spec.kind == "write" and not ctx.allow_writes:
            return self._error(call, "write_not_allowed", "当前运行不允许写操作")
        if ctx.call_counts[spec.name] >= spec.max_calls:
            return self._error(call, "max_calls_exceeded", f"工具 {spec.name} 调用次数已用完")

        try:
            args = spec.args_model.model_validate(call.args)
        except ValidationError as exc:
            return self._error(
                call, "invalid_args", "工具参数校验失败",
                detail={"errors": exc.errors()[:5]},
            )

        ctx.call_counts[spec.name] += 1
        started = time.perf_counter()
        with tracing.span("agent.tool", **{
            "tool.name": spec.name, "tool.kind": spec.kind,
        }) as current:
            try:
                # 工具在新线程执行，必须把租户/用户权限上下文一起带过去，
                # 否则 farmer 的查询会退化成 local（管理员）视图。
                context = contextvars.copy_context()
                future = _TOOL_EXECUTOR.submit(context.run, fn, args, ctx)
                outcome = future.result(timeout=spec.timeout_s)
                latency = round((time.perf_counter() - started) * 1000)
                if not isinstance(outcome, ToolOutcome):
                    raise ToolExecutionError("internal", "工具返回值格式错误")
                tracing.set_attribute(current, "tool.ok", True)
                tracing.set_attribute(current, "tool.latency_ms", latency)
                return ToolResult(
                    call_id=call.call_id,
                    tool=spec.name,
                    ok=True,
                    data=outcome.data,
                    citations=outcome.citations,
                    latency_ms=latency,
                    requires_confirmation=outcome.requires_confirmation,
                )
            except FutureTimeout:
                latency = round((time.perf_counter() - started) * 1000)
                future.cancel()
                tracing.set_attribute(current, "tool.ok", False)
                tracing.set_attribute(current, "tool.error", "timeout")
                return self._error(call, "timeout", f"工具 {spec.name} 超时", retriable=True, latency_ms=latency)
            except ToolExecutionError as exc:
                latency = round((time.perf_counter() - started) * 1000)
                tracing.set_attribute(current, "tool.ok", False)
                tracing.set_attribute(current, "tool.error", exc.code)
                return self._error(call, exc.code, exc.message, retriable=exc.retriable,
                                   detail=exc.detail, latency_ms=latency)
            except Exception as exc:  # 不把 traceback / SQL 细节暴露给模型
                latency = round((time.perf_counter() - started) * 1000)
                tracing.set_attribute(current, "tool.ok", False)
                tracing.set_attribute(current, "tool.error", type(exc).__name__)
                return self._error(call, "internal", f"工具内部错误：{type(exc).__name__}", latency_ms=latency)
