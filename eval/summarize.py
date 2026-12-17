"""汇总逐题结果：把 runs/*.jsonl 变成可写进简历的指标。

    python eval/summarize.py runs/2026-12-16_repair2_test.jsonl --out runs/repair2_test_summary.csv

输出两个 CSV：主指标（metric, numerator, denominator, value）与错误分布（category, count）。
口径见计划书 5.4：执行准确率的分母是应答题数，排除 4 道应拒答题。
"""

from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from pathlib import Path
from typing import Any


def _pct(numerator: int, denominator: int) -> float:
    return round(100.0 * numerator / denominator, 1) if denominator else 0.0


def _percentile(values: list[float], ratio: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round(ratio * (len(ordered) - 1)))))
    return round(ordered[index], 1)


def _classify(record: dict[str, Any]) -> str:
    if record["status"] == "refused":
        return "误拒答"
    if record["status"] != "ok":
        code = record.get("guard_code")
        if code == "cartesian":
            return "护栏拦截·笛卡尔积"
        if code == "cost_too_high":
            return "护栏拦截·代价超限"
        if code:
            return f"护栏拦截·{code}"
        return f"执行失败·{record.get('error_type') or 'other'}"
    reason = record.get("verify_reason") or ""
    if reason.startswith("结果为空"):
        return "可疑结果·空结果"
    if "NULL" in reason:
        return "可疑结果·NULL 主导"
    if "量级" in reason:
        return "可疑结果·量级异常"
    return "结果不一致"


def summarize(records: list[dict[str, Any]]) -> tuple[list[tuple[str, int, int, float]], Counter]:
    answerable = [r for r in records if not r["should_refuse"]]
    refusals = [r for r in records if r["should_refuse"]]
    total_answer = len(answerable)

    matched = [r for r in answerable if r["matched"]]
    strict = [r for r in answerable if r["strict_matched"]]
    valid = [r for r in answerable if r["status"] == "ok"]
    first_round = [r for r in answerable if r["matched"] and r["retry_count"] == 0]
    triggered = [r for r in answerable if r["retry_count"] > 0]
    repaired_ok = [r for r in triggered if r["matched"]]
    false_refusals = [r for r in answerable if r["status"] == "refused"]
    correct_refusals = [r for r in refusals if r["matched"]]

    latencies = [r["total_ms"] for r in records]
    prompt_tokens = [r["usage"].get("prompt_tokens", 0) for r in records]
    completion_tokens = [r["usage"].get("completion_tokens", 0) for r in records]
    calls = [r["llm_calls"] for r in records]

    rows: list[tuple[str, int, int, float]] = [
        ("应答题数", total_answer, total_answer, float(total_answer)),
        ("应拒答题数", len(refusals), len(refusals), float(len(refusals))),
        ("执行准确率", len(matched), total_answer, _pct(len(matched), total_answer)),
        ("严格准确率", len(strict), total_answer, _pct(len(strict), total_answer)),
        ("SQL 合法率", len(valid), total_answer, _pct(len(valid), total_answer)),
        ("首轮通过率", len(first_round), total_answer, _pct(len(first_round), total_answer)),
        ("触发纠错题数", len(triggered), total_answer, _pct(len(triggered), total_answer)),
        ("纠错成功率", len(repaired_ok), len(triggered), _pct(len(repaired_ok), len(triggered))),
        ("拒答正确率", len(correct_refusals), len(refusals), _pct(len(correct_refusals), len(refusals))),
        ("误拒率", len(false_refusals), total_answer, _pct(len(false_refusals), total_answer)),
        (
            "平均纠错轮次",
            sum(r["retry_count"] for r in answerable),
            total_answer,
            round(sum(r["retry_count"] for r in answerable) / total_answer, 2) if total_answer else 0.0,
        ),
        ("平均 LLM 调用次数", sum(calls), len(records), round(sum(calls) / len(records), 2) if records else 0.0),
        (
            "平均输入 token",
            sum(prompt_tokens),
            len(records),
            round(sum(prompt_tokens) / len(records), 0) if records else 0.0,
        ),
        (
            "平均输出 token",
            sum(completion_tokens),
            len(records),
            round(sum(completion_tokens) / len(records), 0) if records else 0.0,
        ),
        ("P50 延迟(ms)", 0, len(records), _percentile(latencies, 0.5)),
        ("P95 延迟(ms)", 0, len(records), _percentile(latencies, 0.95)),
        ("最大单题 token", 0, len(records), float(max((p + c for p, c in zip(prompt_tokens, completion_tokens)), default=0))),
    ]

    error_dist = Counter(
        _classify(r) for r in answerable if not r["matched"]
    )
    return rows, error_dist


def main() -> int:
    parser = argparse.ArgumentParser(description="汇总评测结果")
    parser.add_argument("results", help="run_eval 产出的逐题 JSONL")
    parser.add_argument("--out", required=True, help="汇总 CSV")
    parser.add_argument("--split", default="all", choices=["dev", "test", "all"])
    args = parser.parse_args()

    records = [
        json.loads(line)
        for line in Path(args.results).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    if args.split != "all":
        records = [r for r in records if r["split"] == args.split]
    rows, error_dist = summarize(records)

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["metric", "numerator", "denominator", "value"])
        writer.writerows(rows)

    dist_path = out_path.with_name(f"{out_path.stem}_error_dist.csv")
    with dist_path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["category", "count"])
        for category, count in error_dist.most_common():
            writer.writerow([category, count])

    print(f"{'指标':<18}{'分子':>6}{'分母':>6}{'值':>10}")
    for name, numerator, denominator, value in rows:
        print(f"{name:<18}{numerator:>6}{denominator:>6}{value:>10}")
    print("\n错误分布：")
    for category, count in error_dist.most_common():
        print(f"  {category}: {count}")
    print(f"\n已写出：{out_path} / {dist_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
