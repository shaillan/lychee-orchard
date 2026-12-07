"""可选 OpenTelemetry：没有安装/关闭时全部是 no-op。

默认关闭，避免给本地演示增加依赖；打开后 HTTP、视觉调用、Agent 工具会生成 span。
生产可把 ConsoleSpanExporter 换成 OTLP exporter。
"""
from __future__ import annotations

import threading
from contextlib import contextmanager

from . import config

_lock = threading.Lock()
_initialized = False
_tracer = None


def _get_tracer():
    global _initialized, _tracer
    if not config.OTEL_ENABLED:
        return None
    if _initialized:
        return _tracer
    with _lock:
        if _initialized:
            return _tracer
        _initialized = True
        try:
            from opentelemetry import trace
            from opentelemetry.sdk.resources import Resource
            from opentelemetry.sdk.trace import TracerProvider
            from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter
            from opentelemetry.semconv.resource import ResourceAttributes

            provider = TracerProvider(resource=Resource.create({
                ResourceAttributes.SERVICE_NAME: config.OTEL_SERVICE_NAME,
            }))
            if config.OTEL_EXPORTER != "none":
                provider.add_span_processor(BatchSpanProcessor(ConsoleSpanExporter()))
            trace.set_tracer_provider(provider)
            _tracer = trace.get_tracer("lychee-orchard")
        except Exception:
            _tracer = None
        return _tracer


@contextmanager
def span(name: str, **attributes):
    tracer = _get_tracer()
    if tracer is None:
        yield None
        return
    with tracer.start_as_current_span(name) as current:
        for key, value in attributes.items():
            if value is not None:
                current.set_attribute(key, value)
        try:
            yield current
        except Exception as exc:
            current.record_exception(exc)
            raise


def set_attribute(current, key: str, value) -> None:
    if current is not None and value is not None:
        current.set_attribute(key, value)
