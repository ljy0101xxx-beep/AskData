"""G2：表与函数白名单。表必须在 schema.yaml 内，函数只允许聚合/时间/字符串安全集合。"""

from __future__ import annotations

from sqlglot import exp

from .parse import GuardResult, reject

ALLOWED_FUNCTIONS = {
    # 聚合
    "sum", "avg", "count", "min", "max", "stddev", "stddev_pop", "variance", "var_pop",
    "percentile_cont", "percentile_disc", "string_agg", "array_agg",
    # 数值
    "round", "abs", "ceil", "ceiling", "floor", "greatest", "least", "nullif", "coalesce",
    "power", "sqrt", "mod",
    # 时间
    "date_trunc", "date_part", "extract", "now", "current_date", "current_timestamp",
    "age", "to_char", "to_date", "to_timestamp", "make_date", "date_diff", "interval",
    # 字符串
    "lower", "upper", "trim", "ltrim", "rtrim", "length", "substring", "substr",
    "concat", "concat_ws", "replace", "split_part", "left", "right", "position",
    # 窗口
    "row_number", "rank", "dense_rank", "ntile", "lag", "lead", "first_value", "last_value",
    # 类型
    "cast", "try_cast",
}

# sqlglot 会把部分方言函数归并成自己的节点名，这里映射回业务口径里的名字
FUNCTION_ALIASES = {
    "timestamp_trunc": "date_trunc",
    "datetime_trunc": "date_trunc",
    "str_to_time": "to_timestamp",
    "time_to_str": "to_char",
}


def _function_name(node: exp.Func) -> str:
    if isinstance(node, exp.Anonymous):
        return str(node.name).lower()
    return str(node.sql_name()).lower()


def extract_used_tables(ast: exp.Expression) -> set[str]:
    """返回 SQL 里引用的真实表名（排除 CTE 别名）。"""
    cte_names = {cte.alias_or_name.lower() for cte in ast.find_all(exp.CTE)}
    used: set[str] = set()
    for table in ast.find_all(exp.Table):
        name = table.name.lower()
        if name and name not in cte_names:
            used.add(name)
    return used


def check_whitelist(ast: exp.Expression, allowed_tables: set[str]) -> GuardResult:
    used = extract_used_tables(ast)
    if illegal := used - allowed_tables:
        return reject("table_not_allowed", f"表不在白名单内：{', '.join(sorted(illegal))}")

    # sqlglot 里 AND / OR / = / LIKE / CASE 等表达式节点也继承自 exp.Func，需要排除
    non_callable = (exp.Binary, exp.Unary, exp.Connector, exp.Predicate, exp.Case, exp.If)
    for node in ast.find_all(exp.Func):
        if isinstance(node, non_callable):
            continue
        name = _function_name(node)
        if FUNCTION_ALIASES.get(name, name) not in ALLOWED_FUNCTIONS:
            return reject("function_not_allowed", f"函数不在白名单内：{name}")

    return GuardResult.allow(ast)
