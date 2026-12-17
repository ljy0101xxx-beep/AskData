"""G4：执行代价预检。两道，先便宜后昂贵。

1. 静态笛卡尔积检测（纯 AST，无 IO）：多表 FROM/JOIN 却没有跨表关联条件。
2. EXPLAIN (FORMAT JSON) 读根节点 Total Cost，超过阈值直接拒，避免把全表扫描丢给数据库。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Callable

from sqlglot import exp

# 代价预检器：入参是最终要执行的 SQL，返回估算总代价；拿不到就返回 None
Explainer = Callable[[str], "float | None"]


@dataclass(frozen=True)
class CostReport:
    ok: bool
    code: str = ""
    message: str = ""
    total_cost: float | None = None


def _parse_payload(payload: Any) -> dict[str, Any] | None:
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except json.JSONDecodeError:
            return None
    if isinstance(payload, list):
        payload = payload[0] if payload else None
    if not isinstance(payload, dict):
        return None
    plan = payload.get("Plan")
    return plan if isinstance(plan, dict) else payload


def parse_total_cost(payload: Any) -> float | None:
    """从 EXPLAIN 结果里取根节点的 Total Cost。兼容 dict / list / JSON 字符串三种形态。"""
    plan = _parse_payload(payload)
    if plan is None:
        return None
    try:
        return float(plan.get("Total Cost"))
    except (TypeError, ValueError):
        return None


def _from_node(select: exp.Select) -> exp.From | None:
    # sqlglot 不同版本把 FROM 存在 "from" 或 "from_" 上，两个都认
    return select.args.get("from") or select.args.get("from_") or select.args.get("from")


def _sources(select: exp.Select) -> list[tuple[str, str]]:
    """当前这一层 SELECT 直接引用的数据源：返回 (别名, 原名)，不闯入子查询。"""
    sources: list[tuple[str, str]] = []
    from_ = _from_node(select)
    if from_ is not None and isinstance(from_.this, exp.Table):
        sources.append((from_.this.alias_or_name, from_.this.name))
    for join in select.args.get("joins") or []:
        if isinstance(join.this, exp.Table):
            sources.append((join.this.alias_or_name, join.this.name))
    return [(alias, name) for alias, name in sources if alias]


def _join_has_condition(join: exp.Join) -> bool:
    on = join.args.get("on")
    if on is not None:
        # ON TRUE / ON FALSE 等价于没写关联条件
        return not isinstance(on, exp.Boolean)
    return bool(join.args.get("using"))


def _cross_table_compare(select: exp.Select, aliases: set[str]) -> bool:
    """WHERE 里是否有跨表比较（a.x = b.y），子查询内部的列不算。

    另外把 EXISTS / IN 子查询里引用外层别名的相关子查询也算作关联条件，
    这是 sqlglot 中「相关子查询」最常见的写法，不应当被判成笛卡尔积。
    """
    where = select.args.get("where")
    if where is None:
        return False
    lowered = {alias.lower() for alias in aliases}
    for predicate in where.find_all(exp.Binary):
        if not isinstance(predicate, exp.Predicate):
            continue
        qualifiers = {
            column.table.lower()
            for column in predicate.find_all(exp.Column)
            if column.table and column.find_ancestor(exp.Select) is select
        }
        if len(qualifiers & lowered) >= 2:
            return True
    return False


def check_cartesian(ast: exp.Expression) -> CostReport:
    """多张真实表直接相连却没有任何关联条件才算笛卡尔积。

    CTE / 派生表之间的 CROSS JOIN 是「标量子查询」的常见写法（如 合计 CTE 与明细 CTE 相连），
    不在这里拦；只有两张以上的真实表直接拼在一起、又没有任何 ON/USING/WHERE 关联时才算漏 JOIN。
    """
    cte_names = {cte.alias_or_name.lower() for cte in ast.find_all(exp.CTE)}
    for select in ast.find_all(exp.Select):
        sources = _sources(select)
        base_tables = [alias for alias, name in sources if name.lower() not in cte_names]
        if len(base_tables) < 2:
            continue
        joins = [j for j in (select.args.get("joins") or []) if isinstance(j, exp.Join)]
        if any(_join_has_condition(j) for j in joins):
            continue
        if _cross_table_compare(select, {alias for alias, _ in sources}):
            continue
        return CostReport(
            False,
            code="cartesian",
            message=f"检测到多表查询缺少关联条件：{', '.join(base_tables)}；请补 JOIN ... ON",
        )
    return CostReport(True)


def check_plan_cost(sql: str, threshold: float, explain: Explainer) -> CostReport:
    """EXPLAIN 预估总代价超过阈值即拒绝。预检本身失败（如列名错误）不拦截，交给执行与 repair。"""
    try:
        cost = explain(sql)
    except Exception as exc:  # 预检失败不能变成新的失败源
        return CostReport(True, message=f"代价预检跳过：{type(exc).__name__}: {exc}")
    if cost is None:
        return CostReport(True, message="代价预检跳过：未取到 Total Cost")
    if cost > threshold:
        return CostReport(
            False,
            code="cost_too_high",
            message=f"预估执行代价 {cost:.0f} 超过阈值 {threshold:.0f}，请缩小时间或表范围",
            total_cost=cost,
        )
    return CostReport(True, total_cost=cost)


def explain_total_cost(sql: str) -> float | None:
    """真实 EXPLAIN。只读连接执行，不产生数据读取，只做计划估算。"""
    from ..db.connect import readonly_connection

    with readonly_connection() as conn, conn.cursor() as cur:
        cur.execute(f"EXPLAIN (FORMAT JSON) {sql}")
        row = cur.fetchone()
    return parse_total_cost(row[0] if row else None)
