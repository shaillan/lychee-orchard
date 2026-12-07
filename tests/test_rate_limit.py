"""进程内限流测试。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend import config, rate_limit  # noqa: E402


class RateLimitTest(unittest.TestCase):
    def setUp(self):
        self._old = (config.RATE_LIMIT_ENABLED, config.RATE_LIMIT_PER_MINUTE)
        config.RATE_LIMIT_ENABLED = True
        config.RATE_LIMIT_PER_MINUTE = 2
        rate_limit.reset()

    def tearDown(self):
        config.RATE_LIMIT_ENABLED, config.RATE_LIMIT_PER_MINUTE = self._old
        rate_limit.reset()

    def test_third_call_is_rejected(self):
        rate_limit.check("k")
        rate_limit.check("k")
        with self.assertRaises(rate_limit.RateLimitExceeded):
            rate_limit.check("k")

    def test_buckets_are_isolated(self):
        rate_limit.check("a")
        rate_limit.check("a")
        rate_limit.check("b")
        self.assertTrue(True)


if __name__ == "__main__":
    unittest.main()
