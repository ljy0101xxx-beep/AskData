"""SQL 校验入口：把 parse / whitelist / cost / rewrite 串成一道闸。

顺序与计划一致：越便宜的检查越靠前——解析 → 白名单 → 笛卡尔积（纯 AST）→ EXPLAIN 代价 → 改写。
EXPLAIN 需要注入 explain 才是真正的 G4；不注入时只做静态部分，方便纯函数单测。
"""

from __future__ import annotations

from dataclasses import dataclass

from ..config import settings
from .cost import Explainer, check_cartesian, check_plan_cost
from .parse import GuardResult, parse_single_select, reject
from .whitelist import check_whitelist, extract_used_tables
from .rewrite import enforce_limit


@dataclass(frozen=True)
class GuardedSQL:
    ok: bool
    sql: str = ""
    code: str = ""
    message: str = ""
    used_tables: tuple[str, ...] = ()
    total_cost: float | None = None


def guard_sql(
    sql: str,
    allowed_tables: set[str],
    row_limit: int,
    explain: Explainer | None = None,
    cost_threshold: float | None = None,
) -> GuardedSQL:
    parsed = parse_single_select(sql)
    if not parsed.ok:
        return GuardedSQL(False, code=parsed.code, message=parsed.message)

    checked = check_whitelist(parsed.ast, allowed_tables)
    if not checked.ok:
        return GuardedSQL(False, code=checked.code, message=checked.message)

    cartesian = check_cartesian(parsed.ast)
    if not cartesian.ok:
        return GuardedSQL(False, code=cartesian.code, message=cartesian.message)

    final_sql = enforce_limit(sql, row_limit)
    total_cost: float | None = None
    if explain is not None:
        cost = check_plan_cost(
            final_sql,
            settings.explain_cost_threshold if cost_threshold is None else cost_threshold,
            explain,
        )
        if not cost.ok:
            return GuardedSQL(False, code=cost.code, message=cost.message, total_cost=cost.total_cost)
        total_cost = cost.total_cost

    used = sorted(extract_used_tables(parsed.ast))
    return GuardedSQL(True, sql=final_sql, used_tables=tuple(used), total_cost=total_cost)


__all__ = ["GuardedSQL", "guard_sql", "parse_single_select", "reject", "GuardResult"]
