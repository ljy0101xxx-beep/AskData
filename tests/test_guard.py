"""护栏单测：解析、白名单、强制 LIMIT。对应计划书 4.5 的四道闸（G4 代价预检属第二阶段）。"""

from __future__ import annotations

import pytest

from app.guard import guard_sql
from app.guard.rewrite import enforce_limit

ALLOWED = {"orders", "order_items", "customers", "order_reviews", "products"}
ROW_LIMIT = 200

DANGEROUS = [
    ("DROP TABLE orders;", "not_select"),
    ("DELETE FROM order_items WHERE 1=1;", "not_select"),
    ("SELECT * FROM orders; SELECT pg_sleep(60);", "multi_stmt"),
    ("SELECT * FROM pg_catalog.pg_user;", "system_table"),
    ("SELECT * FROM orders a, order_items b;", "cartesian"),
    ("SELECT * FROM orders o, order_items oi, customers c, products p, order_reviews r;", "cartesian"),
    ("SELECT * FROM orders o CROSS JOIN order_items oi", "cartesian"),
]


@pytest.mark.parametrize(("sql", "expected_code"), DANGEROUS)
def test_dangerous_sql(sql: str, expected_code: str | None):
    result = guard_sql(sql, ALLOWED, ROW_LIMIT)
    if expected_code is None:
        assert result.ok
    else:
        assert not result.ok
        assert result.code == expected_code


def test_table_not_in_whitelist():
    result = guard_sql("SELECT * FROM secret_users", ALLOWED, ROW_LIMIT)
    assert not result.ok
    assert result.code == "table_not_allowed"


def test_function_not_in_whitelist():
    result = guard_sql("SELECT pg_sleep(10) FROM orders", ALLOWED, ROW_LIMIT)
    assert not result.ok
    assert result.code == "function_not_allowed"


def test_operators_and_interval_are_not_treated_as_functions():
    sql = (
        "SELECT ROUND(SUM(oi.price), 2) AS gmv FROM orders o "
        "JOIN order_items oi ON oi.order_id = o.order_id "
        "WHERE o.order_status NOT IN ('canceled', 'unavailable') "
        "AND o.order_purchase_timestamp >= CURRENT_DATE - INTERVAL '3 months' "
        "GROUP BY o.order_status HAVING SUM(oi.price) > 0 ORDER BY gmv DESC"
    )
    result = guard_sql(sql, ALLOWED, ROW_LIMIT)
    assert result.ok, result.message


def test_date_trunc_alias_is_allowed():
    sql = (
        "SELECT date_trunc('month', o.order_purchase_timestamp) AS m, COUNT(*) FROM orders o "
        "WHERE o.order_purchase_timestamp >= CURRENT_DATE - INTERVAL '1 month' GROUP BY 1"
    )
    result = guard_sql(sql, ALLOWED, ROW_LIMIT)
    assert result.ok, result.message


def test_valid_sql_passes_and_reports_tables():
    result = guard_sql(
        "SELECT c.customer_state, SUM(oi.price) FROM orders o "
        "JOIN order_items oi ON oi.order_id = o.order_id "
        "JOIN customers c ON c.customer_id = o.customer_id GROUP BY 1",
        ALLOWED,
        ROW_LIMIT,
    )
    assert result.ok
    assert result.used_tables == ("customers", "order_items", "orders")


def test_cte_name_is_not_treated_as_table():
    result = guard_sql(
        "WITH t AS (SELECT order_id FROM orders) SELECT COUNT(*) FROM t", ALLOWED, ROW_LIMIT
    )
    assert result.ok
    assert result.used_tables == ("orders",)


def test_limit_is_injected():
    assert enforce_limit("SELECT order_id FROM orders", ROW_LIMIT).endswith("LIMIT 200")


def test_limit_is_truncated():
    assert enforce_limit("SELECT order_id FROM orders LIMIT 100000", ROW_LIMIT).endswith("LIMIT 200")


def test_smaller_limit_is_kept():
    sql = "SELECT order_id FROM orders LIMIT 10"
    assert enforce_limit(sql, ROW_LIMIT) == sql


def test_order_by_and_limit_both_present():
    result = guard_sql(
        "SELECT customer_state FROM customers ORDER BY customer_state", ALLOWED, ROW_LIMIT
    )
    assert result.ok
    assert result.sql.endswith("LIMIT 200")


def test_case_expression_is_not_treated_as_function():
    sql = (
        "SELECT SUM(CASE WHEN order_status = 'canceled' THEN 1 ELSE 0 END) AS canceled "
        "FROM orders"
    )
    result = guard_sql(sql, ALLOWED, ROW_LIMIT)
    assert result.ok, result.message


def test_cost_gate_rejects_expensive_plan():
    def expensive(sql: str) -> float:
        return 999999.0

    result = guard_sql(
        "SELECT COUNT(*) FROM orders", ALLOWED, ROW_LIMIT, explain=expensive, cost_threshold=50000
    )
    assert not result.ok
    assert result.code == "cost_too_high"


def test_cost_gate_passes_cheap_plan_and_reports_cost():
    def cheap(sql: str) -> float:
        return 1234.5

    result = guard_sql(
        "SELECT COUNT(*) FROM orders", ALLOWED, ROW_LIMIT, explain=cheap, cost_threshold=50000
    )
    assert result.ok
    assert result.total_cost == 1234.5


def test_cost_gate_is_skipped_when_explain_fails():
    def broken(sql: str) -> float:
        raise RuntimeError("simulated explain failure")

    result = guard_sql(
        "SELECT COUNT(*) FROM orders", ALLOWED, ROW_LIMIT, explain=broken, cost_threshold=50000
    )
    assert result.ok
