"""置信度校准工具测试：ECE 与 risk-coverage 的确定性计算。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools.calibrate_vision import (  # noqa: E402
    expected_calibration_error,
    risk_coverage,
    summarize,
)


class CalibrationTest(unittest.TestCase):
    def test_ece_tiny_example(self):
        # 0.8 箱 2 个（1 对 1 错），0.9 箱 1 个（对）：
        # ECE = 2/3*|0.8-0.5| + 1/3*|0.9-1.0|
        self.assertAlmostEqual(
            expected_calibration_error([(0.8, True), (0.8, False), (0.9, True)]),
            0.2333,
            places=4,
        )

    def test_risk_coverage_high_confidence_first(self):
        items = [
            {"pred": "A", "confidence": 0.95, "correct": True, "abstained": False},
            {"pred": "B", "confidence": 0.85, "correct": True, "abstained": False},
            {"pred": "C", "confidence": 0.55, "correct": False, "abstained": False},
            {"pred": "无法判断", "confidence": 0.2, "correct": True, "abstained": True},
        ]
        rows = risk_coverage(items)
        first = rows[0]
        self.assertEqual(first["coverage_pct"], 10)
        self.assertEqual(first["accuracy"], 1.0)
        self.assertEqual(first["min_confidence"], 0.95)

    def test_summary_counts_abstain_as_incorrect_but_not_answered(self):
        items = [
            {"label": "A", "pred": "A", "confidence": 0.9, "correct": True},
            {"label": "A", "pred": "B", "confidence": 0.7, "correct": False},
            {"label": "B", "pred": "无法判断", "confidence": 0.1,
             "correct": True, "abstained": True},
        ]
        report = summarize(items)
        self.assertEqual(report["total"], 3)
        self.assertEqual(report["correct"], 2)
        self.assertEqual(report["answered"], 2)
        self.assertEqual(report["answered_correct"], 1)
        self.assertAlmostEqual(report["accuracy"], 2 / 3, places=4)
        self.assertAlmostEqual(report["answered_accuracy"], 0.5, places=4)


if __name__ == "__main__":
    unittest.main()
