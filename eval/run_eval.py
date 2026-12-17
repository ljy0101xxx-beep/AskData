"""逐题评测：跑 Agent、比对结果集、逐题落盘。

用法（计划书 5.6）：
    python eval/run_eval.py --questions eval/questions_v1.jsonl --split test \
        --max-repair 2 --out runs/2026-12-16_repair2_test.jsonl

--max-repair 同时决定 MAX_REPAIR_ROUNDS 与 MAX_LLM_CALLS(=max_repair+1)，
两组对比只需改这一个参数，其余 Prompt 与数据完全一致。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))


def main() -> int:
    parser = argparse.ArgumentParser(description="Text-to-SQL 评测")
    parser.add_argument("--questions", default="eval/questions_v1.jsonl")
    parser.add_argument("--split", default="all", choices=["dev", "test", "all"])
    parser.add_argument("--mode", default="full", choices=["full", "recall"], help="full=全量 DDL，recall=向量召回")
    parser.add_argument("--max-repair", type=int, default=0, help="最大纠错轮次，0 即基线")
    parser.add_argument("--temperature", type=float, default=0.0)
    parser.add_argument("--out", required=True, help="逐题结果 JSONL")
    parser.add_argument("--resume", action="store_true", help="跳过 out 里已有的 qid")
    parser.add_argument("--limit", type=int, default=0, help="只跑前 N 题，冒烟用")
    args = parser.parse_args()

    os.environ["SCHEMA_MODE"] = args.mode
    os.environ["MAX_REPAIR_ROUNDS"] = str(args.max_repair)
    os.environ["MAX_LLM_CALLS"] = str(max(args.max_repair + 1, 1))
    os.environ["LLM_TEMPERATURE"] = str(args.temperature)

    from compare import compare_results

    from app.db.execute import execute_readonly
    from app.graph.build import graph

    questions = [
        json.loads(line)
        for line in Path(args.questions).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    if args.split != "all":
        questions = [q for q in questions if q["split"] == args.split]
    if args.limit:
        questions = questions[: args.limit]

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    done: set[str] = set()
    if args.resume and out_path.exists():
        for line in out_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                done.add(json.loads(line)["qid"])

    print(
        f"split={args.split} mode={args.mode} questions={len(questions)} "
        f"max_repair={args.max_repair} out={out_path}"
    )
    with out_path.open("a", encoding="utf-8") as out:
        for question in questions:
            if question["qid"] in done:
                continue
            record = run_one(question, graph, execute_readonly, compare_results)
            out.write(json.dumps(record, ensure_ascii=False) + "\n")
            out.flush()
            print(
                f"{record['qid']} {record['type']:<9} {record['status']:<8} "
                f"match={record['matched']} retry={record['retry_count']} "
                f"ms={record['total_ms']:.0f} "
                f"tokens={record['usage'].get('prompt_tokens', 0)}+{record['usage'].get('completion_tokens', 0)}"
            )
    return 0


def run_one(question: dict, graph, execute_readonly, compare_results) -> dict:
    started = time.perf_counter()
    try:
        state = graph.invoke({"question": question["question"], "retry_count": 0, "llm_calls": 0})
    except Exception as exc:  # 评测脚本要记录而不是崩掉，单题异常不能污染其余题
        state = {
            "status": "failed",
            "error_type": "internal",
            "error_msg": f"{type(exc).__name__}: {exc}",
            "trace": [],
        }
    total_ms = round((time.perf_counter() - started) * 1000, 1)

    record = {
        "qid": question["qid"],
        "question": question["question"],
        "type": question["type"],
        "difficulty": question["difficulty"],
        "split": question["split"],
        "should_refuse": question["should_refuse"],
        "status": state.get("status") or "failed",
        "sql_final": state.get("sql"),
        "sql_history": state.get("sql_history", []),
        "used_tables": state.get("used_tables", []),
        "recalled_tables": state.get("tables", []),
        "columns": state.get("columns", []),
        "row_count": state.get("row_count", 0),
        "retry_count": state.get("retry_count", 0),
        "llm_calls": state.get("llm_calls", 0),
        "usage": state.get("usage", {}),
        "verify_reason": state.get("verify_reason"),
        "error_type": state.get("error_type"),
        "error_msg": state.get("error_msg"),
        "guard_code": state.get("guard_code"),
        "explain_cost": state.get("explain_cost"),
        "refuse_reason": state.get("refuse_reason"),
        "total_ms": total_ms,
        "latency_ms": {entry["node"]: entry["ms"] for entry in state.get("trace", [])},
        "trace": state.get("trace", []),
    }

    if question["should_refuse"]:
        matched = record["status"] == "refused"
        record.update(
            matched=matched,
            strict_matched=matched,
            match_reason="" if matched else "应拒答但没有拒答",
            gold_rows=0,
        )
        return record

    gold = execute_readonly(question["gold_sql"])
    if not gold.ok:
        record.update(
            matched=False,
            strict_matched=False,
            match_reason=f"gold SQL 执行失败：{gold.error_msg}",
            gold_rows=0,
        )
        return record

    result = compare_results(
        state.get("rows") or [],
        state.get("columns") or [],
        gold.rows,
        gold.columns,
        question["gold_sql"],
    )
    record.update(
        matched=result.equal,
        strict_matched=result.strict,
        match_reason=result.reason,
        gold_rows=gold.row_count,
    )
    return record


if __name__ == "__main__":
    raise SystemExit(main())
