"""提示词版本号。

改提示词时同步改这里；评测报告和调用日志会记录版本，
避免「准确率变了但不知道是哪版提示词」。
"""
from __future__ import annotations

VISION_PROMPT_VERSION = "vision-2026-12-07"
AGENT_PROMPT_VERSION = "agent-2026-12-07"
