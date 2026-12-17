"""LangGraph 状态定义：所有节点只读写这个 State，便于落盘与回放。"""

from __future__ import annotations

import operator
from typing import Annotated, Any, TypedDict


def _add_usage(left: dict[str, int] | None, right: dict[str, int] | None) -> dict[str, int]:
    """多次 LLM 调用的 token 累加，评测要算单题成本。"""
    merged = dict(left or {})
    for key, value in (right or {}).items():
        merged[key] = merged.get(key, 0) + value
    return merged


class AgentState(TypedDict, total=False):
    # 输入
    question: str
    intent: dict[str, Any]
    # 上下文
    tables: list[str]
    ddl: str
    metric_prompt: str
    metric_def: str
    metric_name: str
    data_range: str
    # 生成
    sql: str
    sql_history: Annotated[list[str], operator.add]
    assumptions: list[str]
    usage: Annotated[dict[str, int], _add_usage]
    llm_calls: int
    repair_context: dict[str, Any]
    # 执行
    columns: list[str]
    rows: list[list[Any]]
    row_count: int
    truncated_rows: bool
    truncated_columns: bool
    verdict: str
    verify_reason: str
    explain_cost: float | None
    # 失败与拒绝
    status: str
    error_type: str
    error_msg: str
    guard_code: str
    refuse_reason: str
    retry_count: int
    # 呈现
    used_tables: list[str]
    chart: dict[str, Any] | None
    conclusion: str | None
    trace: Annotated[list[dict[str, Any]], operator.add]
