"""Trace：一次请求一行 JSONL，按 qid 可回放每个节点。零依赖，评测脚本可直接消费。"""

from __future__ import annotations

import functools
import json
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from .config import settings


def timed(node_name: str) -> Callable:
    """节点计时装饰器。trace 字段在 State 里用 add reducer 合并，所以只返回新增的一条。"""

    def decorator(fn: Callable) -> Callable:
        @functools.wraps(fn)
        def wrapper(state: dict) -> dict:
            started = time.perf_counter()
            out = fn(state) or {}
            entry: dict[str, Any] = {
                "node": node_name,
                "ms": round((time.perf_counter() - started) * 1000, 1),
            }
            for key in ("status", "error_type"):
                if key in out:
                    entry[key] = out[key]
            out["trace"] = out.get("trace", []) + [entry]
            return out

        return wrapper

    return decorator


def node_latency(trace: list[dict]) -> dict[str, float]:
    return {entry["node"]: entry["ms"] for entry in trace}


def write_trace(record: dict[str, Any]) -> Path:
    settings.trace_dir.mkdir(parents=True, exist_ok=True)
    path = settings.trace_dir / f"{datetime.now():%Y-%m-%d}.jsonl"
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    return path
