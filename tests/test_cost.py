"""G4 单测：EXPLAIN 代价解析、笛卡尔积静态检测、阈值拒与跳过策略。全部纯函数，不连库。"""

from __future__ import annotations

import pytest
import sqlglot

from app.guard.cost import check_cartesian, check_plan_cost, parse_total_cost


@pytest.mark.parametrize(
    "payload",
    [
        [{"Plan": {"Node Type": "Aggregate", "Total Cost": 1234.5}}],
        {"Plan": {"Total Cost": 1234.5}},
        '[{"Plan": {"Total Cost": 1234.5}}]',
    ],
)
def test_parse_total_cost_accepts_all_payload_shapes(payload):
    assert parse_total_cost(payload) == 1234.5


def test_parse_total_cost_returns_none_for_garbage():
    assert parse_total_cost(None) is None
    assert parse_total_cost({"Plan": {}}) is None
    assert parse_total_cost("not json") is None


def _ast(sql: str):
    return sqlglot.parse_one(sql, read="postgres")


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM orders o, order_items oi",
        "SELECT * FROM orders o CROSS JOIN order_items oi",
        "SELECT o.order_id FROM orders o JOIN order_items oi ON TRUE",
    ],
)
def test_cartesian_is_rejected(sql: str):
    report = check_cartesian(_ast(sql))
    assert not report.ok
    assert report.code == "cartesian"


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM orders o JOIN order_items oi ON oi.order_id = o.order_id",
        "SELECT * FROM orders o JOIN order_items oi USING (order_id)",
        "SELECT * FROM orders o, customers c WHERE o.customer_id = c.customer_id",
        "WITH t AS (SELECT order_id FROM orders) SELECT COUNT(*) FROM t",
        (
            "SELECT * FROM orders o JOIN (SELECT order_id, SUM(price) AS s FROM order_items "
            "GROUP BY order_id) x ON x.order_id = o.order_id"
        ),
        # CTE 之间的 CROSS JOIN 是「合计 + 明细」的常见写法，不是漏 JOIN
        (
            "WITH total AS (SELECT SUM(price) AS s FROM order_items) "
            "SELECT o.order_id, t.s FROM orders o, total t"
        ),
    ],
)
def test_valid_joins_are_allowed(sql: str):
    assert check_cartesian(_ast(sql)).ok


def test_plan_cost_over_threshold_is_rejected():
    report = check_plan_cost("SELECT 1", 50000, lambda sql: 80000.0)
    assert not report.ok
    assert report.code == "cost_too_high"
    assert report.total_cost == 80000.0


def test_plan_cost_under_threshold_is_allowed():
    report = check_plan_cost("SELECT 1", 50000, lambda sql: 120.0)
    assert report.ok
    assert report.total_cost == 120.0


def test_plan_cost_skips_when_explainer_raises():
    def broken(sql: str) -> float:
        raise RuntimeError("boom")

    report = check_plan_cost("SELECT 1", 50000, broken)
    assert report.ok
    assert "跳过" in report.message


def test_plan_cost_skips_when_cost_unknown():
    report = check_plan_cost("SELECT 1", 50000, lambda sql: None)
    assert report.ok
