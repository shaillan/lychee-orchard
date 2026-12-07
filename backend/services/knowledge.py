"""知识库关键词检索。

18 类规模不需要向量库：名称/别名精确命中优先，其余字段做加权子串匹配。
返回结构化知识条目，planner 只能引用这里返回的内容。
"""
from __future__ import annotations

from ..rules import PESTS


def normalize_class(raw: str) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    if text in PESTS:
        return text
    lowered = text.lower()
    for name, info in PESTS.items():
        aliases = [str(a).lower() for a in (info.get("aliases") or [])]
        if lowered == name.lower() or lowered in aliases:
            return name
    for name, info in PESTS.items():
        aliases = [str(a).lower() for a in (info.get("aliases") or [])]
        if name in text or any(a and a in lowered for a in aliases):
            return name
    return ""


def _item(name: str, info: dict) -> dict:
    diff = info.get("differential") or {}
    return {
        "name": name,
        "kind": info.get("kind"),
        "risk": info.get("risk"),
        "latin": info.get("latin"),
        "symptoms": info.get("symptoms") or "",
        "host_parts": list(info.get("host_parts") or []),
        "peak_months": list(info.get("peak_months") or []),
        "monitoring": info.get("monitoring") or "",
        "differential": {
            "confusable": list(diff.get("confusable") or []),
            "distinguishing": list(diff.get("distinguishing") or []),
        },
        "non_chemical": list(info.get("non_chemical") or []),
        "biological": list(info.get("biological") or []),
    }


def search_knowledge(query: str, limit: int = 3) -> list[dict]:
    text = str(query or "").strip()
    if not text:
        return []
    canonical = normalize_class(text)
    if canonical:
        return [_item(canonical, PESTS[canonical])]

    lowered = text.lower()
    scored: list[tuple[int, str]] = []
    for name, info in PESTS.items():
        fields = [
            (name, 10),
            (" ".join(str(a) for a in (info.get("aliases") or [])), 8),
            (info.get("symptoms") or "", 4),
            (info.get("monitoring") or "", 3),
            (info.get("timing") or "", 2),
            (info.get("notes") or "", 2),
            (" ".join(info.get("host_parts") or []), 2),
            (" ".join(info.get("non_chemical") or []), 2),
            (" ".join(info.get("biological") or []), 1),
        ]
        diff = info.get("differential") or {}
        fields.append((" ".join(diff.get("confusable") or []), 2))
        fields.append((" ".join(diff.get("distinguishing") or []), 2))
        score = 0
        for value, weight in fields:
            hay = str(value).lower()
            if lowered in hay:
                score += weight
        if score:
            scored.append((score, name))
    scored.sort(key=lambda pair: (-pair[0], pair[1]))
    return [_item(name, PESTS[name]) for _, name in scored[: max(1, min(int(limit), 5))]]
