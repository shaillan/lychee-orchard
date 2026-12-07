"""轻量可观测性：进程内计数器 / 直方图 + Prometheus 文本输出。

不引入第三方依赖。指标只保存在进程内，单 worker 演示够用；
多 worker 部署时应换成 Prometheus client / OTLP。
"""
from __future__ import annotations

import threading
from collections import defaultdict

_BUCKETS = (0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 30, 60, 120)


def _labels(**labels) -> str:
    if not labels:
        return ""
    parts = []
    for key in sorted(labels):
        value = str(labels[key]).replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")
        parts.append(f'{key}="{value}"')
    return "{" + ",".join(parts) + "}"


class Metrics:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counters: dict[tuple[str, str], float] = defaultdict(float)
        self._hist: dict[tuple[str, str], list[float]] = {}

    def reset(self) -> None:
        with self._lock:
            self._counters.clear()
            self._hist.clear()

    def inc(self, name: str, value: float = 1, **labels) -> None:
        key = (name, _labels(**labels))
        with self._lock:
            self._counters[key] += value

    def observe(self, name: str, value: float, **labels) -> None:
        key = (name, _labels(**labels))
        with self._lock:
            row = self._hist.setdefault(key, [0.0] * (len(_BUCKETS) + 2))
            for i, edge in enumerate(_BUCKETS):
                if value <= edge:
                    row[i] += 1
            row[-2] += value
            row[-1] += 1

    # ------------------------------------------------------------------
    # 业务埋点
    # ------------------------------------------------------------------
    def on_vision_call(self, fields: dict) -> None:
        purpose = fields.get("purpose") or "unknown"
        status = fields.get("status") or "unknown"
        model = fields.get("model") or "unknown"
        self.inc("orchard_vision_calls_total", purpose=purpose, status=status, model=model)
        latency = fields.get("latency_ms")
        if latency is not None:
            self.observe("orchard_vision_latency_seconds", float(latency) / 1000, purpose=purpose)
        for key in ("prompt_tokens", "completion_tokens", "total_tokens", "image_tokens"):
            value = fields.get(key)
            if value:
                self.inc(f"orchard_vision_{key}_total", float(value))
        pixels = fields.get("image_pixels")
        if pixels:
            self.inc("orchard_vision_image_pixels_total", float(pixels))

    def on_agent_event(self, event: dict) -> None:
        name = event.get("event")
        if name == "run_start":
            self.inc("orchard_agent_run_started_total")
            return
        if name == "final":
            self.inc("orchard_agent_runs_total", status="ok")
            return
        if name == "fallback":
            reason = "unknown"
            if isinstance(event.get("result_summary"), dict):
                reason = event["result_summary"].get("reason") or "unknown"
            self.inc("orchard_agent_runs_total", status="fallback", reason=reason)
            return
        if name == "tool":
            tool = event.get("tool") or "unknown"
            ok = "true"
            summary = event.get("result_summary")
            if isinstance(summary, dict):
                ok = "true" if summary.get("ok") else "false"
            self.inc("orchard_agent_tool_calls_total", tool=tool, ok=ok)
            latency = event.get("latency_ms")
            if latency is not None:
                self.observe("orchard_agent_tool_latency_seconds", float(latency) / 1000, tool=tool)
            return
        if name == "planner":
            model = "unknown"
            summary = event.get("result_summary")
            if isinstance(summary, dict):
                model = summary.get("model") or "unknown"
            self.inc("orchard_agent_planner_calls_total", model=model)
            tokens = event.get("tokens") or {}
            for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
                value = tokens.get(key)
                if value:
                    self.inc(f"orchard_agent_{key}_total", float(value))
            latency = event.get("latency_ms")
            if latency is not None:
                self.observe("orchard_agent_planner_latency_seconds", float(latency) / 1000, model=model)
            return
        if name == "planner_invalid":
            self.inc("orchard_agent_planner_invalid_total")

    # ------------------------------------------------------------------
    # 输出
    # ------------------------------------------------------------------
    def render(self) -> str:
        with self._lock:
            counters = dict(self._counters)
            hist = {k: list(v) for k, v in self._hist.items()}
        lines: list[str] = []
        for name in sorted({name for name, _ in counters}):
            lines.append(f"# TYPE {name} counter")
            for (n, labels), value in sorted(counters.items()):
                if n == name:
                    lines.append(f"{n}{labels} {value:g}")
        for name in sorted({name for name, _ in hist}):
            lines.append(f"# TYPE {name} histogram")
            for (n, labels), row in sorted(hist.items()):
                if n != name:
                    continue
                for i, edge in enumerate(_BUCKETS):
                    label_text = labels[:-1] + ("," if labels else "{") + f'le="{edge:g}"' + "}"
                    lines.append(f"{n}_bucket{label_text} {row[i]:g}")
                label_text = labels[:-1] + ("," if labels else "{") + 'le="+Inf"' + "}"
                lines.append(f"{n}_bucket{label_text} {row[-1]:g}")
                lines.append(f"{n}_sum{labels} {row[-2]:g}")
                lines.append(f"{n}_count{labels} {row[-1]:g}")
        return "\n".join(lines) + "\n"

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "counters": {f"{name}{labels}": value for (name, labels), value in self._counters.items()},
                "histograms": {f"{name}{labels}": {"sum": row[-2], "count": row[-1]}
                               for (name, labels), row in self._hist.items()},
            }


metrics = Metrics()


def reset_metrics() -> None:
    metrics.reset()
