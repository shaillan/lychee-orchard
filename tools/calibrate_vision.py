"""视觉识别置信度校准报告：ECE + risk-coverage + 分类别召回。

输入是 tools/eval_vision.py 生成的 JSON（items 里含 confidence / correct /
abstained）。不重新调用模型，纯离线统计。

    E:/python.exe tools/calibrate_vision.py \
      --input data/eval/ab-896.json \
      --out data/eval/calibration-896.md \
      --json data/eval/calibration-896.json
"""
from __future__ import annotations

import argparse
import json
import statistics
from datetime import datetime
from pathlib import Path


def _answered(item: dict) -> bool:
    if item.get("abstained"):
        return False
    return bool(item.get("pred")) and item.get("pred") != "无法判断"


def expected_calibration_error(pairs: list[tuple[float, bool]], bins: int = 10) -> float:
    """pairs = [(confidence, correct)]；返回按样本数加权的 ECE。"""
    if not pairs:
        return 0.0
    buckets: list[list[tuple[float, bool]]] = [[] for _ in range(bins)]
    for confidence, correct in pairs:
        index = min(bins - 1, max(0, int(float(confidence) * bins)))
        buckets[index].append((float(confidence), bool(correct)))
    total = len(pairs)
    ece = 0.0
    for bucket in buckets:
        if not bucket:
            continue
        avg_conf = sum(c for c, _ in bucket) / len(bucket)
        accuracy = sum(1 for _, ok in bucket if ok) / len(bucket)
        ece += (len(bucket) / total) * abs(avg_conf - accuracy)
    return round(ece, 4)


def risk_coverage(items: list[dict]) -> list[dict]:
    """按置信度从高到低覆盖，返回每个覆盖比例的已作答准确率。"""
    answered = [it for it in items if _answered(it) and it.get("confidence") is not None]
    if not answered:
        return []
    ordered = sorted(answered, key=lambda it: float(it["confidence"]), reverse=True)
    out = []
    for pct in (10, 20, 30, 40, 50, 60, 70, 80, 90, 100):
        take = max(1, round(len(ordered) * pct / 100))
        subset = ordered[:take]
        correct = sum(1 for it in subset if it.get("correct"))
        out.append({
            "coverage_pct": pct,
            "samples": take,
            "accuracy": round(correct / take, 4),
            "min_confidence": round(float(subset[-1]["confidence"]), 4),
        })
    return out


def recommend_threshold(items: list[dict], target: float = 0.85) -> dict | None:
    """找到达到目标已作答准确率的最低置信度阈值。"""
    answered = [it for it in items if _answered(it) and it.get("confidence") is not None]
    if not answered:
        return None
    ordered = sorted(answered, key=lambda it: float(it["confidence"]), reverse=True)
    best = None
    correct = 0
    for index, item in enumerate(ordered, 1):
        if item.get("correct"):
            correct += 1
        accuracy = correct / index
        if accuracy >= target:
            best = {
                "target_accuracy": target,
                "threshold": round(float(item["confidence"]), 4),
                "coverage_pct": round(index / len(ordered) * 100, 1),
                "samples": index,
                "accuracy": round(accuracy, 4),
            }
    return best


def summarize(items: list[dict]) -> dict:
    valid = [it for it in items if not it.get("error")]
    answered = [it for it in valid if _answered(it)]
    all_correct = [it for it in valid if it.get("correct")]
    answered_correct = [it for it in answered if it.get("correct")]
    pairs = [
        (float(it["confidence"]), bool(it.get("correct")))
        for it in answered if it.get("confidence") is not None
    ]
    by_class: dict[str, dict] = {}
    for it in valid:
        label = it.get("label") or "未知"
        bucket = by_class.setdefault(label, {"label": label, "total": 0, "correct": 0})
        bucket["total"] += 1
        if it.get("correct"):
            bucket["correct"] += 1
    classes = []
    for bucket in sorted(by_class.values(), key=lambda b: -b["total"]):
        classes.append({
            **bucket,
            "recall": round(bucket["correct"] / bucket["total"], 4) if bucket["total"] else 0.0,
        })
    confidences = [float(it["confidence"]) for it in answered if it.get("confidence") is not None]
    return {
        "total": len(valid),
        "answered": len(answered),
        "correct": len(all_correct),
        "answered_correct": len(answered_correct),
        "abstained": len(valid) - len(answered),
        "accuracy": round(len(all_correct) / len(valid), 4) if valid else 0.0,
        "answered_accuracy": round(len(answered_correct) / len(answered), 4) if answered else 0.0,
        "coverage": round(len(answered) / len(valid), 4) if valid else 0.0,
        "ece": expected_calibration_error(pairs),
        "confidence_mean": round(statistics.fmean(confidences), 4) if confidences else 0.0,
        "risk_coverage": risk_coverage(valid),
        "recommended_threshold": recommend_threshold(valid),
        "by_class": classes,
    }


def render_markdown(report: dict, source: str) -> str:
    lines = [
        "# 视觉识别置信度校准报告",
        "",
        f"- 来源：`{source}`",
        f"- 生成时间：{datetime.now().isoformat(timespec='seconds')}",
        f"- 样本：{report['total']}，已作答：{report['answered']}，拒答：{report['abstained']}",
        f"- 总体准确率：{report['accuracy']:.1%}",
        f"- 已作答准确率：{report['answered_accuracy']:.1%}",
        f"- 覆盖率：{report['coverage']:.1%}",
        f"- ECE：{report['ece']:.4f}（越小越校准）",
        f"- 平均置信度：{report['confidence_mean']:.4f}",
    ]
    rec = report.get("recommended_threshold")
    if rec:
        lines.append(
            f"- 目标 {rec['target_accuracy']:.0%} 准确率的建议阈值："
            f"{rec['threshold']:.2f}（覆盖 {rec['coverage_pct']}%，{rec['samples']} 张）"
        )
    lines += [
        "",
        "## Risk–Coverage",
        "",
        "| 覆盖率 | 样本 | 准确率 | 最低置信度 |",
        "|---:|---:|---:|---:|",
    ]
    for row in report["risk_coverage"]:
        lines.append(
            f"| {row['coverage_pct']}% | {row['samples']} | "
            f"{row['accuracy']:.1%} | {row['min_confidence']:.3f} |"
        )
    lines += ["", "## 分类别召回", "", "| 类别 | 样本 | 正确 | 召回 |", "|---|---:|---:|---:|"]
    for row in report["by_class"]:
        lines.append(
            f"| {row['label']} | {row['total']} | {row['correct']} | {row['recall']:.1%} |"
        )
    lines += [
        "",
        "## 怎么读",
        "",
        "- ECE 高说明「置信度 0.9」并不真的代表 90% 正确，需要校准或调整阈值；",
        "- Risk–Coverage 用于选阈值：例如只保留置信度最高的 60% 样本时，准确率是否明显上升；",
        "- 分类别召回用于定位长尾类别，不要只看总体准确率。",
        "",
    ]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", default="data/eval/ab-896.json")
    parser.add_argument("--out", default="data/eval/calibration-896.md")
    parser.add_argument("--json", default="data/eval/calibration-896.json")
    args = parser.parse_args()

    source = json.loads(Path(args.input).read_text(encoding="utf-8"))
    report = summarize(source.get("items") or [])
    report["source"] = args.input

    if args.json:
        Path(args.json).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json).write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(render_markdown(report, args.input), encoding="utf-8")

    print(f"样本 {report['total']}，已作答准确率 {report['answered_accuracy']:.1%}，"
          f"ECE {report['ece']:.4f}")
    print(f"报告：{args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
