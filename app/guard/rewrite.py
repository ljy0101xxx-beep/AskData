"""G3：改写。无 LIMIT 时追加，超过上限时截断，避免一次拉全表。"""

from __future__ import annotations

import sqlglot
from sqlglot import exp


def _limit_value(ast: exp.Expression) -> int | None:
    node = ast.args.get("limit")
    if not isinstance(node, exp.Limit):
        return None
    value = node.expression
    if isinstance(value, exp.Literal) and value.is_int:
        return int(value.this)
    return None


def enforce_limit(sql: str, limit: int) -> str:
    """返回强制带上（且不超过）limit 的 SQL 文本。"""
    ast = sqlglot.parse_one(sql, read="postgres")
    existing = _limit_value(ast)
    target = limit if existing is None else min(existing, limit)
    if existing == target:
        return sql.strip()

    ast.set("limit", None)
    ast = ast.limit(target)
    return ast.sql(dialect="postgres")
