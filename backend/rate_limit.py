"""进程内滑动窗口限流：保护上传、识别、巡园 job、Agent 诊断。

单 worker 演示足够；多 worker 要换 Redis 令牌桶。
"""
from __future__ import annotations

import threading
import time
from collections import defaultdict, deque

from . import config

_LOCK = threading.Lock()
_BUCKETS: dict[str, deque] = defaultdict(deque)


class RateLimitExceeded(RuntimeError):
    def __init__(self, retry_after: int):
        super().__init__(f"请求过于频繁，请 {retry_after} 秒后再试")
        self.retry_after = retry_after


def check(key: str, *, limit: int | None = None, window: int = 60) -> None:
    if not config.RATE_LIMIT_ENABLED:
        return
    limit = limit or config.RATE_LIMIT_PER_MINUTE
    now = time.monotonic()
    with _LOCK:
        bucket = _BUCKETS[key]
        cutoff = now - window
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if len(bucket) >= limit:
            retry_after = max(1, int(window - (now - bucket[0])) + 1)
            raise RateLimitExceeded(retry_after)
        bucket.append(now)


def reset() -> None:
    with _LOCK:
        _BUCKETS.clear()
