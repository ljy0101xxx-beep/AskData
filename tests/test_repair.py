"""verify + repair 回环的单测：不连库、不调真实 LLM，用桩函数验证状态机与预算。

覆盖四件事：
1. 执行报错 → repair 回灌原始报错 → 第二次生成成功；
2. 修复后 SQL 与上一版几乎一样 → 判定无进展，立即终止；
3. MAX_LLM_CALLS / MAX_REPAIR_ROUNDS 双重上限生效；
4. 护栏拒绝不回环（越权表 / 超代价不进 repair）。
"""

from __future__ import annotations

import types

import pytest

import app.graph.nodes as nodes
from app.db.execute import ExecResult
from app.graph.build import build_graph
from app.graph.nodes import _topn, verify


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("差评率最高的 5 个州", 5),
        ("最近 3 个月 GMV 前 5 名", 5),
        ("2018 年 8 月 25 日到 8 月 31 日这一周有多少单", None),
        ("每州只给一个", None),
        ("首单到末单间隔超过 100 天", None),
    ],
)
def test_topn_extraction(question: str, expected: int | None):
    assert _topn(question) == expected


def test_verify_passes_typical_result():
    out = verify(
        {
            "question": "差评率最高的 5 个州",
            "columns": ["state"],
            "rows": [["SP"]] * 27,
            "row_count": 27,
        }
    )
    assert out["verdict"] == "pass"


@pytest.fixture
def offline(monkeypatch):
    """切断外部依赖：数据时间范围、EXPLAIN、执行都换成桩。"""
    monkeypatch.setattr(nodes, "data_time_range", lambda: "orders 覆盖 2016-09-04 至 2018-10-17")
    monkeypatch.setattr(nodes, "explain_total_cost", lambda sql: 100.0)
    return monkeypatch


def _ok_result(rows: list[list]) -> ExecResult:
    return ExecResult(ok=True, columns=["v"], rows=rows, row_count=len(rows))


def test_repair_fixes_unknown_column(offline):
    calls: list[tuple[str, str]] = []

    def fake_chat(task: str, system: str, user: str):
        calls.append((task, user))
        if task == "generate":
            return {"sql": "SELECT amount FROM orders", "assumptions": []}, {"prompt_tokens": 10, "completion_tokens": 5}
        return {"sql": "SELECT COUNT(*) AS orders FROM orders"}, {"prompt_tokens": 20, "completion_tokens": 5}

    result = ExecResult(
        ok=False,
        error_type="unknown_column",
        error_msg='[SQLSTATE 42703] column "amount" does not exist',
    )
    offline.setattr(nodes, "chat_json", fake_chat)
    offline.setattr(nodes, "execute_readonly", lambda sql: result if "amount" in sql else _ok_result([[99441]]))

    state = build_graph().invoke({"question": "一共有多少订单？", "retry_count": 0, "llm_calls": 0})

    assert state["status"] == "ok"
    assert state["verdict"] == "pass"
    assert state["retry_count"] == 1
    assert state["llm_calls"] == 2
    assert len(state["sql_history"]) == 2
    # 原始报错必须原样回灌，而不是让模型自己总结
    assert 'SQLSTATE 42703' in calls[1][1]
    assert "amount" in calls[1][1]


def test_no_progress_stops_repair_loop(offline):
    same_sql = "SELECT COUNT(*) AS orders FROM orders"
    calls: list[str] = []

    def fake_chat(task: str, system: str, user: str):
        calls.append(task)
        return {"sql": same_sql}, {"prompt_tokens": 10, "completion_tokens": 5}

    error = ExecResult(ok=False, error_type="syntax", error_msg="[SQLSTATE 42601] syntax error")
    offline.setattr(nodes, "chat_json", fake_chat)
    offline.setattr(nodes, "execute_readonly", lambda sql: error)

    state = build_graph().invoke({"question": "一共有多少订单？", "retry_count": 0, "llm_calls": 0})

    assert state["error_type"] == "no_progress"
    assert state["status"] == "failed"
    assert state["retry_count"] == 1
    # 第一次生成 + 一次修复尝试，之后因相似度终止，不会无限重试
    assert state["llm_calls"] == 2


def test_max_llm_calls_caps_repair(offline):
    offline.setattr(
        nodes,
        "settings",
        types.SimpleNamespace(max_repair_rounds=2, max_llm_calls=1, row_limit=200),
    )
    calls: list[str] = []

    def fake_chat(task: str, system: str, user: str):
        calls.append(task)
        return {"sql": "SELECT amount FROM orders"}, {"prompt_tokens": 10, "completion_tokens": 5}

    error = ExecResult(ok=False, error_type="unknown_column", error_msg="column amount does not exist")
    offline.setattr(nodes, "chat_json", fake_chat)
    offline.setattr(nodes, "execute_readonly", lambda sql: error)

    state = build_graph().invoke({"question": "一共有多少订单？", "retry_count": 0, "llm_calls": 0})

    assert state["status"] == "failed"
    assert state["llm_calls"] == 1
    assert calls == ["generate"]


def test_guard_rejection_does_not_loop(offline):
    calls: list[str] = []

    def fake_chat(task: str, system: str, user: str):
        calls.append(task)
        return {"sql": "SELECT * FROM secret_users"}, {"prompt_tokens": 10, "completion_tokens": 5}

    offline.setattr(nodes, "chat_json", fake_chat)
    offline.setattr(nodes, "execute_readonly", lambda sql: pytest.fail("guard 拒绝后不应执行"))

    state = build_graph().invoke({"question": "一共有多少订单？", "retry_count": 0, "llm_calls": 0})

    assert state["status"] == "failed"
    assert state["guard_code"] == "table_not_allowed"
    assert state["retry_count"] == 0
    assert calls == ["generate"]
