"""Planner 客户端：OpenAI 兼容文本调用 + 确定性脚本。"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Callable, Protocol

import httpx

from .. import config
from .registry import ToolRegistry
from .schemas import PlannerAction


class PlannerError(RuntimeError):
    pass


class PlannerProtocolError(PlannerError):
    pass


@dataclass
class PlannerReply:
    content: str
    model: str = ""
    usage: dict = field(default_factory=dict)
    latency_ms: int = 0
    # 原生 tool calling 需要把 assistant.tool_calls 原样放回消息历史，
    # 并用 tool_call_id 关联 observation；JSON-action 模式下这两个字段为空。
    assistant_message: dict | None = None
    tool_call_id: str | None = None
    finish_reason: str | None = None


class PlannerClient(Protocol):
    mode: str

    def complete(self, messages: list[dict], *, timeout: float | None = None) -> PlannerReply:
        ...


def parse_action(content: str) -> PlannerAction:
    text = str(content or "").strip()
    # GLM-4.1V-Thinking 会输出 <think>...</think> 和 <|begin_of_box|> 包裹；
    # 思维链里可能复述示例 JSON，必须剥掉，否则会误取第一段示例。
    text = re.sub(r"<think\b.*?</think>", "", text, flags=re.S | re.I).strip()
    text = re.sub(r"</?answer>", "", text, flags=re.I).strip()
    text = re.sub(r"<\|[^|]*\|>", "", text).strip()
    if text.startswith("```"):
        lines = [line for line in text.splitlines() if not line.strip().startswith("```")]
        text = "\n".join(lines).strip()
    start = text.find("{")
    if start < 0:
        raise PlannerProtocolError("没有找到 JSON 对象")
    try:
        obj, _ = json.JSONDecoder().raw_decode(text[start:])
        return PlannerAction.model_validate(obj)
    except Exception as exc:
        raise PlannerProtocolError(f"PlannerAction 校验失败：{type(exc).__name__}: {exc}")


class OpenAICompatPlanner:
    mode = "llm"

    def __init__(
        self,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        timeout: float | None = None,
        transport: Callable[[dict], object] | None = None,
    ) -> None:
        self.api_key = api_key if api_key is not None else config.AGENT_API_KEY
        self.base_url = base_url or config.AGENT_BASE_URL
        self.model = model or config.AGENT_MODEL
        self.timeout = timeout if timeout is not None else config.AGENT_TIMEOUT
        self.transport = transport

    def complete(self, messages: list[dict], *, timeout: float | None = None) -> PlannerReply:
        if not self.api_key or not self.base_url:
            raise PlannerError("planner_not_configured")
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": config.AGENT_TEMPERATURE,
        }
        if config.AGENT_MAX_TOKENS:
            payload["max_tokens"] = config.AGENT_MAX_TOKENS
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        started = time.perf_counter()
        last_error = ""
        for attempt in range(2):
            try:
                if self.transport:
                    resp = self.transport(payload)
                else:
                    resp = httpx.post(
                        self.base_url, headers=headers, json=payload,
                        timeout=timeout if timeout is not None else self.timeout,
                    )
                status = int(getattr(resp, "status_code", 200))
                if status >= 400:
                    last_error = f"HTTP {status}"
                    if status in (429, 500, 502, 503, 504) and attempt == 0:
                        time.sleep(0.8)
                        continue
                    raise PlannerError(last_error)
                body = resp.json()
                choices = body.get("choices") or []
                if not choices:
                    raise PlannerProtocolError("响应缺少 choices")
                content = (choices[0].get("message") or {}).get("content") or ""
                usage = body.get("usage") or {}
                latency = round((time.perf_counter() - started) * 1000)
                return PlannerReply(
                    content=content,
                    model=str(body.get("model") or self.model),
                    finish_reason=choices[0].get("finish_reason"),
                    usage={
                        "prompt_tokens": int(usage.get("prompt_tokens") or 0),
                        "completion_tokens": int(usage.get("completion_tokens") or 0),
                        "total_tokens": int(usage.get("total_tokens") or 0),
                    },
                    latency_ms=latency,
                )
            except PlannerError:
                raise
            except Exception as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                if attempt == 0:
                    time.sleep(0.8)
                    continue
                raise PlannerError(last_error)
        raise PlannerError(last_error or "planner_failed")


class NativeToolCallingPlanner:
    """原生 tool calling 适配器。

    请求侧把 ToolSpec 转成 OpenAI `tools` JSON Schema；响应侧把
    `assistant.tool_calls` 归一成内部 JSON-action，同时保留原始
    assistant 消息和 tool_call_id，让编排器能用标准 `role=tool` 回填结果。

    当前编排器一次只执行一个工具动作；模型并行返回多个 tool_calls 时只取第一个。
    """

    mode = "native"

    def __init__(
        self,
        registry: ToolRegistry,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        timeout: float | None = None,
        transport: Callable[[dict], object] | None = None,
    ) -> None:
        self.registry = registry
        self.api_key = api_key if api_key is not None else config.AGENT_API_KEY
        self.base_url = base_url or config.AGENT_BASE_URL
        self.model = model or config.AGENT_MODEL
        self.timeout = timeout if timeout is not None else config.AGENT_TIMEOUT
        self.transport = transport

    def _tools(self) -> list[dict]:
        return [
            {
                "type": "function",
                "function": {
                    "name": spec.name,
                    "description": spec.description,
                    "parameters": spec.input_schema(),
                },
            }
            for spec in self.registry.specs()
        ]

    def complete(self, messages: list[dict], *, timeout: float | None = None) -> PlannerReply:
        if not self.api_key or not self.base_url:
            raise PlannerError("planner_not_configured")
        payload = {
            "model": self.model,
            "messages": messages,
            "tools": self._tools(),
            "tool_choice": "auto",
            "temperature": config.AGENT_TEMPERATURE,
        }
        if config.AGENT_MAX_TOKENS:
            payload["max_tokens"] = config.AGENT_MAX_TOKENS
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        started = time.perf_counter()
        last_error = ""
        for attempt in range(2):
            try:
                if self.transport:
                    resp = self.transport(payload)
                else:
                    resp = httpx.post(
                        self.base_url, headers=headers, json=payload,
                        timeout=timeout if timeout is not None else self.timeout,
                    )
                status = int(getattr(resp, "status_code", 200))
                if status >= 400:
                    last_error = f"HTTP {status}"
                    if status in (429, 500, 502, 503, 504) and attempt == 0:
                        time.sleep(0.8)
                        continue
                    raise PlannerError(last_error)
                body = resp.json()
                choices = body.get("choices") or []
                if not choices:
                    raise PlannerProtocolError("响应缺少 choices")
                message = choices[0].get("message") or {}
                usage = body.get("usage") or {}
                latency = round((time.perf_counter() - started) * 1000)
                tool_calls = message.get("tool_calls") or []
                if tool_calls:
                    first = tool_calls[0] or {}
                    function = first.get("function") or {}
                    name = str(function.get("name") or "")
                    raw_args = function.get("arguments")
                    if isinstance(raw_args, str):
                        try:
                            args = json.loads(raw_args) if raw_args.strip() else {}
                        except ValueError as exc:
                            raise PlannerProtocolError(
                                f"tool_calls.arguments 不是合法 JSON：{exc}")
                    elif isinstance(raw_args, dict):
                        args = raw_args
                    else:
                        args = {}
                    action = {"action": "tool", "tool": name, "args": args}
                    assistant_message = message
                    if len(tool_calls) > 1:
                        # 编排器一次只执行一个动作；只回填第一个，避免上下文里
                        # 留有没有对应 tool result 的 tool_call。
                        assistant_message = {**message, "tool_calls": [first]}
                    return PlannerReply(
                        content=json.dumps(action, ensure_ascii=False),
                        model=str(body.get("model") or self.model),
                        finish_reason=choices[0].get("finish_reason"),
                        usage=_usage(usage),
                        latency_ms=latency,
                        assistant_message=assistant_message,
                        tool_call_id=str(first.get("id") or "") or None,
                    )
                content = message.get("content") or ""
                if not content:
                    raise PlannerProtocolError("响应既没有 tool_calls 也没有 content")
                return PlannerReply(
                    content=content,
                    model=str(body.get("model") or self.model),
                    finish_reason=choices[0].get("finish_reason"),
                    usage=_usage(usage),
                    latency_ms=latency,
                    assistant_message=message,
                )
            except PlannerError:
                raise
            except Exception as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                if attempt == 0:
                    time.sleep(0.8)
                    continue
                raise PlannerError(last_error)
        raise PlannerError(last_error or "planner_failed")


def _usage(raw: dict) -> dict:
    return {
        "prompt_tokens": int(raw.get("prompt_tokens") or 0),
        "completion_tokens": int(raw.get("completion_tokens") or 0),
        "total_tokens": int(raw.get("total_tokens") or 0),
    }


class ScriptedPlanner:
    """测试/评测用：按脚本返回固定 JSON，不访问网络。"""

    mode = "scripted"

    def __init__(self, script: list[str | dict]):
        self.script = list(script)
        self.index = 0
        self.usage: list[dict] = []

    def complete(self, messages: list[dict], *, timeout: float | None = None) -> PlannerReply:
        if self.index >= len(self.script):
            raise PlannerError("script_exhausted")
        item = self.script[self.index]
        self.index += 1
        content = item if isinstance(item, str) else json.dumps(item, ensure_ascii=False)
        usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
        self.usage.append(usage)
        return PlannerReply(content=content, model="scripted", usage=usage, latency_ms=0)
