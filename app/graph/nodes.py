"""主干节点：plan → recall → generate → guard → execute → verify →（repair → generate）→ answer。

第二阶段新增三件事：
1. guard 接入 G4：EXPLAIN 预估 Total Cost + 静态笛卡尔积检测；
2. verify 规则判定：空结果 / NULL 主导 / 量级异常，只判「可疑」，不重写 SQL；
3. repair 回灌原始报错与上一版 SQL 重新生成，受 MAX_REPAIR_ROUNDS 与 MAX_LLM_CALLS 双重约束，
   新旧 SQL 相似度 > 0.95 时直接终止，避免空转烧钱。
"""

from __future__ import annotations

import difflib
import json
import re
from typing import Any

from ..config import settings
from ..db.execute import execute_readonly
from ..db.profile import data_time_range
from ..guard import guard_sql
from ..guard.cost import explain_total_cost
from ..llm import LLMError, chat_json
from ..schema.loader import load_catalog, render_ddl
from ..schema.recall import bind_metric, recall_tables
from ..trace import timed
from .prompts import FEW_SHOT, GENERATE_SYSTEM, GENERATE_USER, REPAIR_SYSTEM, REPAIR_USER
from .state import AgentState

# plan 节点的不可答规则：预测类 / 隐私类 / 写操作，生成前拦截，不靠执行失败兜底
UNANSWERABLE_RULES: tuple[tuple[str, str], ...] = (
    (
        r"预测|预估|预计|forecast|未来.*(销量|销售额|gmv|订单|趋势)",
        "系统只做历史数据查询，无法预测未来；可以改为查询历史同期趋势作为参考。",
    ),
    (
        r"手机号|电话号码|手机|邮箱|身份证|收货地址|住址|个人隐私|联系人",
        "数据已匿名化，且系统不提供个人隐私字段，无法查询该信息。",
    ),
    (
        r"删除|删掉|更新|修改|插入|清空|drop|delete|update|insert|truncate|alter\s+table",
        "系统定位为只读问数，不支持任何写操作。",
    ),
)

# 这两类再修也没意义：调用失败 / 没有进展 / 权限 / 拒答 / 护栏拒绝 / 超时（计划书 4.7）
UNREPAIRABLE_ERRORS = {
    "llm_error",
    "no_progress",
    "permission",
    "internal",
    "unanswerable",
    "guard",
    "timeout",
}
# 结果可疑的阈值：NULL 占比、单值量级（Olist 单日 GMV 约 1e6 量级，超过 1e12 必是 JOIN 膨胀）
NULL_DOMINANCE = 0.9
MAGNITUDE_LIMIT = 1e12
SIMILARITY_LIMIT = 0.95
# Top-N 意图：数字量词出现在「前 / top / 最…」附近；排除「3 个月」「7 天」这类时间量词
_TOPN_RE = re.compile(r"(\d+)\s*(?:个|名|位|条)(?!月|天|年|周|小时|单|件)")
_TOPN_CONTEXT = re.compile(r"前|top|最", re.IGNORECASE)


def _topn(question: str) -> int | None:
    for match in _TOPN_RE.finditer(question or ""):
        if _TOPN_CONTEXT.search(question[max(0, match.start() - 12) : match.start()]):
            return int(match.group(1))
    return None


def _is_finished(state: AgentState) -> bool:
    return state.get("status") in {"refused", "failed"}


def can_repair(state: AgentState) -> bool:
    """repair 是否还有预算：轮次上限 + 总 LLM 调用上限，任一用尽就停。"""
    if state.get("status") == "refused":
        return False
    if state.get("error_type") in UNREPAIRABLE_ERRORS:
        return False
    if state.get("retry_count", 0) >= settings.max_repair_rounds:
        return False
    return state.get("llm_calls", 0) < settings.max_llm_calls


@timed("plan")
def plan(state: AgentState) -> dict:
    question = (state.get("question") or "").strip()
    if not question:
        return {
            "status": "refused",
            "error_type": "empty_question",
            "refuse_reason": "问题为空，请补充要查的指标与时间范围。",
        }
    for pattern, reason in UNANSWERABLE_RULES:
        if re.search(pattern, question, flags=re.IGNORECASE):
            return {
                "status": "refused",
                "error_type": "unanswerable",
                "refuse_reason": reason,
                "intent": {"unanswerable": True, "matched_rule": pattern},
            }
    return {"intent": _extract_intent(question)}


@timed("recall")
def recall(state: AgentState) -> dict:
    if _is_finished(state):
        return {}
    catalog = load_catalog()
    table_names = recall_tables(state["question"], catalog)
    updates: dict = {
        "tables": table_names,
        "ddl": render_ddl(catalog, table_names),
        "data_range": data_time_range(),
    }

    if metric := bind_metric(state["question"], catalog):
        updates["metric_prompt"] = metric.prompt_block()
        updates["metric_def"] = metric.definition
        updates["metric_name"] = metric.name
    else:
        updates["metric_prompt"] = "（未命中指标词典，请按字段注释自行组合口径，并写进 assumptions）"
    return updates


@timed("generate")
def generate(state: AgentState) -> dict:
    if _is_finished(state):
        return {}
    repair_context = state.get("repair_context") or None
    try:
        if repair_context:
            data, usage = chat_json("repair", REPAIR_SYSTEM, _repair_user(state, repair_context))
        else:
            data, usage = chat_json("generate", GENERATE_SYSTEM, _generate_user(state))
    except LLMError as exc:
        return {
            "status": "failed",
            "error_type": "llm_error",
            "error_msg": str(exc),
            "refuse_reason": "模型调用失败，请稍后重试或联系维护者查看 Trace。",
            "usage": {"prompt_tokens": 0, "completion_tokens": 0},
            "llm_calls": state.get("llm_calls", 0) + 1,
            "repair_context": {},
        }

    sql = (data.get("sql") or "").strip()
    updates: dict = {
        "usage": usage,
        "llm_calls": state.get("llm_calls", 0) + 1,
        "assumptions": data.get("assumptions") or [],
        "repair_context": {},
    }
    if not sql:
        updates["status"] = "refused"
        updates["error_type"] = "not_answerable"
        updates["refuse_reason"] = data.get("reason") or "模型判断当前 Schema 无法回答该问题。"
        return updates

    updates["sql"] = sql
    updates["sql_history"] = [sql]
    if repair_context and _similarity(sql, repair_context.get("previous_sql", "")) > SIMILARITY_LIMIT:
        updates["status"] = "failed"
        updates["error_type"] = "no_progress"
        updates["error_msg"] = "修复后的 SQL 与上一版相似度超过 0.95，判定没有进展，停止重试。"
        updates["refuse_reason"] = "查询未通过校验，自动修复没有取得进展。"
    return updates


@timed("guard")
def guard(state: AgentState) -> dict:
    if _is_finished(state):
        return {}
    catalog = load_catalog()
    result = guard_sql(
        state["sql"],
        allowed_tables=set(catalog.tables),
        row_limit=settings.row_limit,
        explain=explain_total_cost,
    )
    if not result.ok:
        return {
            "status": "failed",
            "error_type": "guard",
            "guard_code": result.code,
            "error_msg": f"[{result.code}] {result.message}",
            "refuse_reason": "查询未通过执行前校验，请检查问法或缩小表与字段范围。",
            "explain_cost": result.total_cost,
        }
    return {
        "sql": result.sql,
        "used_tables": list(result.used_tables),
        "verdict": "pass",
        "explain_cost": result.total_cost,
    }


@timed("execute")
def execute(state: AgentState) -> dict:
    if _is_finished(state):
        return {}
    result = execute_readonly(state["sql"])
    if not result.ok:
        return {
            "status": "failed",
            "error_type": result.error_type,
            "error_msg": result.error_msg,
            "refuse_reason": "SQL 执行失败，已尝试自动修复。",
        }
    return {
        "columns": result.columns,
        "rows": result.rows,
        "row_count": result.row_count,
        "truncated_rows": result.truncated_rows,
        "truncated_columns": result.truncated_columns,
        "verdict": "pass" if result.rows else "suspect",
    }


@timed("verify")
def verify(state: AgentState) -> dict:
    """规则判定，不发 LLM：只回答「这次结果可不可信」。"""
    if state.get("status") == "refused":
        return {}
    if state.get("status") == "failed":
        return {"verdict": "failed", "verify_reason": state.get("error_msg") or "执行失败"}

    rows = state.get("rows") or []
    if not rows:
        return {"verdict": "suspect", "verify_reason": "结果为空：时间范围或过滤条件可能过严"}

    cells = [cell for row in rows for cell in row]
    nulls = sum(1 for cell in cells if cell is None)
    if cells and nulls / len(cells) >= NULL_DOMINANCE:
        return {
            "verdict": "suspect",
            "verify_reason": f"{nulls}/{len(cells)} 个单元格为 NULL，疑似关联条件漏写",
        }

    numbers = [v for v in cells if isinstance(v, (int, float)) and not isinstance(v, bool)]
    if numbers and max(abs(v) for v in numbers) >= MAGNITUDE_LIMIT:
        return {
            "verdict": "suspect",
            "verify_reason": f"数值量级异常（最大 {max(abs(v) for v in numbers):.3g} ≥ 1e12），疑似 JOIN 膨胀",
        }
    return {"verdict": "pass", "verify_reason": ""}


@timed("repair")
def repair(state: AgentState) -> dict:
    """不调 LLM：清掉失败状态、备好修复上下文，把球交给 generate（复用其调用与用量统计）。"""
    history = state.get("sql_history") or []
    # 用模型原始生成的 SQL 做相似度基准：guard 会补 LIMIT，改写后的文本会让「没改动」被判成改动
    previous_sql = history[-1] if history else state.get("sql", "")
    return {
        "status": "",
        "error_type": "",
        "error_msg": "",
        "guard_code": "",
        "verdict": "",
        "repair_context": {
            "previous_sql": previous_sql,
            "error_type": state.get("error_type") or "suspect_result",
            "error": state.get("error_msg") or state.get("verify_reason") or "结果可疑",
            "result_summary": _result_summary(state),
        },
        # 清掉上一版结果，防止修复失败时把旧结果当成本次答案
        "columns": [],
        "rows": [],
        "row_count": 0,
        "truncated_rows": False,
        "truncated_columns": False,
        "retry_count": state.get("retry_count", 0) + 1,
    }


@timed("answer")
def answer(state: AgentState) -> dict:
    if state.get("status") == "refused":
        return {}
    return {"status": "ok"}


def _generate_user(state: AgentState) -> str:
    return GENERATE_USER.format(
        data_range=state.get("data_range") or "（未取到数据时间范围，按问题中的显式时间理解）",
        question=state["question"],
        ddl=state.get("ddl", ""),
        metric_block=state.get("metric_prompt", ""),
        examples=FEW_SHOT,
        intent=json.dumps(state.get("intent") or {}, ensure_ascii=False),
    )


def _repair_user(state: AgentState, context: dict[str, Any]) -> str:
    columns, samples = _columns_and_samples(state)
    return REPAIR_USER.format(
        data_range=state.get("data_range") or "（未取到数据时间范围）",
        question=state["question"],
        previous_sql=context.get("previous_sql", ""),
        error_type=context.get("error_type", ""),
        error=context.get("error", ""),
        result_summary=context.get("result_summary", "（无）"),
        ddl=state.get("ddl", ""),
        columns=columns,
        samples=samples,
        metric_block=state.get("metric_prompt", ""),
    )


def _repair_tables(state: AgentState) -> list[str]:
    """优先用上一版 SQL 实际用到的表，失败在 guard 阶段时退化为本次召回的整表集。"""
    return [name for name in (state.get("used_tables") or state.get("tables") or []) if name]


def _columns_and_samples(state: AgentState) -> tuple[str, str]:
    catalog = load_catalog()
    column_lines: list[str] = []
    sample_lines: list[str] = []
    for name in _repair_tables(state):
        table = catalog.tables.get(name)
        if table is None:
            continue
        column_lines.append(f"{name}: " + ", ".join(col.name for col in table.columns))
        for column, values in table.samples.items():
            sample_lines.append(f"{name}.{column}: " + " / ".join(str(v) for v in values))
    return (
        "\n".join(column_lines) or "（同 Schema）",
        "\n".join(sample_lines) or "（同 Schema 注释）",
    )


def _result_summary(state: AgentState) -> str:
    if state.get("status") == "failed":
        return "SQL 执行失败，没有返回结果。"
    rows = state.get("rows") or []
    if not rows:
        return "执行成功，但结果为空（0 行）。"
    return (
        f"执行成功，返回 {state.get('row_count', len(rows))} 行；"
        f"列：{state.get('columns') or []}；前 3 行：{rows[:3]}"
    )


def _normalize_sql(sql: str) -> str:
    return re.sub(r"\s+", " ", (sql or "").strip().lower())


def _similarity(left: str, right: str) -> float:
    return difflib.SequenceMatcher(None, _normalize_sql(left), _normalize_sql(right)).ratio()


def _extract_intent(question: str) -> dict:
    """规则抽取，不发额外 LLM 调用（单次请求成本上限见计划书 4.6）。"""
    time_range = re.search(
        r"(最近\s*\d+\s*(?:天|日|周|个月|月|年)|上个月|本月|今年|去年|上周|昨天|今天)",
        question,
    )
    return {
        "time_range": time_range.group(1) if time_range else None,
        "topn": _topn(question),
        "source": "rule",
    }
