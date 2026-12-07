"""评测 / 预标注的视觉调用缓存：同一张图 + 同一套配置只调用一次。

为什么单独放 tools 而不是 backend：
- 生产请求要的是「短期幂等」，评测要的是「同配置可复现」，两者缓存键和生命周期不同；
- 缓存只在本地 `data/eval/cache/`，已 gitignore，不会进仓库。

缓存键 = sha256(图片) + pipeline_fingerprint()，
后者覆盖提示词、模型、复核开关和图片格式；任一配置变化都会自动 miss，
避免「改了提示词却复用旧结果」掩盖回归。
提示词或后处理逻辑变化但指纹没变时，用 `--no-cache`（或删 cache 目录）强制重跑。
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
from datetime import datetime
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

from backend import ai_service  # noqa: E402

CACHE_DIR = Path(os.environ.get("VISION_EVAL_CACHE_DIR", "").strip()
                 or BASE_DIR / "data" / "eval" / "cache")


def key_for(image_bytes: bytes) -> str:
    digest = hashlib.sha256(image_bytes).hexdigest()
    fingerprint = ai_service.pipeline_fingerprint()
    return hashlib.sha256(f"{digest}|{fingerprint}".encode("utf-8")).hexdigest()


def load(image_bytes: bytes, enabled: bool = True) -> dict | None:
    if not enabled:
        return None
    path = CACHE_DIR / f"{key_for(image_bytes)}.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    result = payload.get("result")
    return result if isinstance(result, dict) else None


def save(image_bytes: bytes, result: dict, enabled: bool = True) -> None:
    """只缓存真实云端给出的完整结果；mock / cloud_failed 不缓存。"""
    if not enabled or not isinstance(result, dict):
        return
    source = str(result.get("source") or "")
    if result.get("is_mock") or source.startswith(("mock", "cloud_failed")):
        return
    payload = {
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "pipeline_version": ai_service.pipeline_fingerprint(),
        "result": result,
    }
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        path = CACHE_DIR / f"{key_for(image_bytes)}.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
    except OSError:
        pass


def recognize_cached(image_bytes: bytes, enabled: bool = True) -> tuple[dict, bool]:
    """返回 (结果, 是否命中缓存)；未命中时调用识别并回写缓存。"""
    cached = load(image_bytes, enabled)
    if cached is not None:
        return cached, True
    result = ai_service.recognize(image_bytes)
    save(image_bytes, result, enabled)
    return result, False
