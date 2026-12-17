"""LLM 客户端：只用 OpenAI 兼容协议，DeepSeek / Qwen 改 base_url 与 model 即可。

mock 模式用于无 Key 的离线冒烟（只按关键词返回固定 SQL），不参与评测。
"""

from __future__ import annotations

import json
import re
from typing import Any

from .config import settings

_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.S)


class LLMError(RuntimeError):
    """调用失败或响应无法解析成 JSON。"""


def chat_json(task: str, system: str, user: str) -> tuple[dict[str, Any], dict[str, int]]:
    """返回 (解析后的 JSON, token 用量)。"""
    if settings.llm_provider == "mock":
        return _mock(task, user), {"prompt_tokens": 0, "completion_tokens": 0}
    if not settings.llm_api_key:
        raise LLMError("LLM_API_KEY 未配置；离线冒烟可设置 LLM_PROVIDER=mock")

    from openai import OpenAI  # 延迟导入：mock 模式下不需要该依赖

    client = OpenAI(api_key=settings.llm_api_key, base_url=settings.llm_base_url or None)
    try:
        resp = client.chat.completions.create(
            model=settings.llm_model,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            temperature=settings.llm_temperature,
            response_format={"type": "json_object"},
        )
    except Exception as exc:  # 网络、限流、鉴权统一包装成可解释失败
        raise LLMError(f"{type(exc).__name__}: {exc}") from exc

    text = (resp.choices[0].message.content or "").strip()
    usage = resp.usage
    return _loads(text), {
        "prompt_tokens": usage.prompt_tokens if usage else 0,
        "completion_tokens": usage.completion_tokens if usage else 0,
    }


def _loads(text: str) -> dict[str, Any]:
    if match := _FENCE.search(text):
        text = match.group(1).strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise LLMError(f"响应不是合法 JSON：{text[:200]}") from exc
    if not isinstance(data, dict):
        raise LLMError(f"响应不是 JSON 对象：{text[:200]}")
    return data


def _mock(task: str, user: str) -> dict[str, Any]:
    """离线冒烟用：命中几个关键词就给一条固定 SQL，不追求正确性。"""
    if task != "generate":
        return {}
    # 只看问题段，避免被 Schema/指标口径里的字词误导
    fenced = user.split("【问题】", 1)[-1].split("【", 1)[0]
    if "取消" in fenced:
        sql = (
            "SELECT COUNT(*) AS canceled_orders FROM orders "
            "WHERE order_status = 'canceled'"
        )
    elif ("州" in fenced or "省" in fenced) and any(k in fenced for k in ("GMV", "gmv", "销售额", "成交额")):
        sql = (
            "SELECT c.customer_state AS state, ROUND(SUM(oi.price), 2) AS gmv "
            "FROM orders o "
            "JOIN order_items oi ON oi.order_id = o.order_id "
            "JOIN customers c ON c.customer_id = o.customer_id "
            "WHERE o.order_status NOT IN ('canceled', 'unavailable') "
            "GROUP BY c.customer_state ORDER BY gmv DESC"
        )
    elif "差评" in fenced:
        sql = (
            "SELECT COUNT(DISTINCT r.order_id) AS bad_orders FROM order_reviews r "
            "WHERE r.review_score <= 2"
        )
    elif "支付方式" in fenced:
        sql = (
            "SELECT p.payment_type, COUNT(DISTINCT p.order_id) AS orders FROM order_payments p "
            "GROUP BY p.payment_type ORDER BY orders DESC"
        )
    elif "订单" in fenced:
        sql = "SELECT COUNT(*) AS orders FROM orders"
    else:
        return {"sql": None, "assumptions": [], "reason": "mock 模式只覆盖少量关键词，无法生成 SQL"}
    return {"sql": sql, "assumptions": ["离线 mock 模式：按关键词返回固定 SQL"], "reason": None}
