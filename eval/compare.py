"""结果集比对：执行准确率的主口径。

约定（计划书 5.5）：
- 列名忽略（按位置比），列顺序不同在严格口径算错；
- gold 有 ORDER BY 才比行序，否则按多重集比；
- 浮点相对误差 ≤1e-4 或绝对误差 ≤0.01 视为相等；
- NULL 只与 NULL 相等，NULL 与 0 不等；
- 两边都空算对，一边空一边非空算错；
- 时间统一归一：`2018-01-01T00:00:00` 与 `2018-01-01` 视为同一天，但 `2018-01` 不等于 `2018-01-01`；
- gold 含 LIMIT 时，预测结果先截断到同样行数。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

import sqlglot
from sqlglot import exp

REL_TOL = 1e-4
ABS_TOL = 0.01
_MIDNIGHT = re.compile(r"^(\d{4}-\d{2}-\d{2})[T ]00:00:00(?:\.0+)?$")


@dataclass(frozen=True)
class MatchResult:
    equal: bool
    strict: bool
    reason: str = ""


def _root(sql: str) -> exp.Expression | None:
    try:
        return sqlglot.parse_one(sql, read="postgres")
    except Exception:
        return None


def has_order_by(sql: str) -> bool:
    ast = _root(sql)
    if not isinstance(ast, exp.Select):
        return False
    return ast.args.get("order") is not None or ast.args.get("order_") is not None


def limit_value(sql: str) -> int | None:
    ast = _root(sql)
    if ast is None:
        return None
    node = ast.args.get("limit")
    if not isinstance(node, exp.Limit):
        return None
    value = node.expression
    if isinstance(value, exp.Literal) and value.is_int:
        return int(value.this)
    return None


def _norm_str(value: str) -> str:
    match = _MIDNIGHT.match(value.strip())
    return match.group(1) if match else value.strip()


def _cell_equal(left: Any, right: Any) -> bool:
    if left is None or right is None:
        return left is None and right is None
    if isinstance(left, bool) or isinstance(right, bool):
        return left == right
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        a, b = float(left), float(right)
        if a == b:
            return True
        return abs(a - b) <= max(ABS_TOL, REL_TOL * max(abs(a), abs(b)))
    if isinstance(left, str) and isinstance(right, str):
        return _norm_str(left) == _norm_str(right)
    return left == right


def _row_equal(left: list[Any], right: list[Any]) -> bool:
    if len(left) != len(right):
        return False
    return all(_cell_equal(a, b) for a, b in zip(left, right))


def _multiset_equal(pred: list[list[Any]], gold: list[list[Any]]) -> bool:
    if len(pred) != len(gold):
        return False
    remaining = list(gold)
    for row in pred:
        for index, candidate in enumerate(remaining):
            if _row_equal(row, candidate):
                remaining.pop(index)
                break
        else:
            return False
    return not remaining


def _ordered_equal(pred: list[list[Any]], gold: list[list[Any]]) -> bool:
    if len(pred) != len(gold):
        return False
    return all(_row_equal(p, g) for p, g in zip(pred, gold))


def _columns_equal(pred: list[str], gold: list[str]) -> bool:
    if len(pred) != len(gold):
        return False
    return all(str(p).strip().lower() == str(g).strip().lower() for p, g in zip(pred, gold))


def compare_results(
    pred_rows: list[list[Any]],
    pred_columns: list[str],
    gold_rows: list[list[Any]],
    gold_columns: list[str],
    gold_sql: str,
) -> MatchResult:
    if (limit := limit_value(gold_sql)) is not None:
        pred_rows = pred_rows[:limit]
    ordered = has_order_by(gold_sql)

    if not pred_rows or not gold_rows:
        # 空结果是合法答案：两边都空才算对
        if pred_rows or gold_rows:
            return MatchResult(False, False, f"行数不一致：预测 {len(pred_rows)} / 标准 {len(gold_rows)}")
        return MatchResult(True, _columns_equal(pred_columns, gold_columns), "两边都为空")

    equal = _ordered_equal(pred_rows, gold_rows) if ordered else _multiset_equal(pred_rows, gold_rows)
    if not equal:
        if len(pred_rows) != len(gold_rows):
            return MatchResult(False, False, f"行数不一致：预测 {len(pred_rows)} / 标准 {len(gold_rows)}")
        if ordered:
            return MatchResult(False, False, "行序或取值不一致（gold 含 ORDER BY）")
        return MatchResult(False, False, "结果集多重集不一致")

    strict = _columns_equal(pred_columns, gold_columns)
    return MatchResult(True, strict, "" if strict else "结果一致但列名或列顺序不同")
