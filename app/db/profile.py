"""数据概况：把数据时间范围注入 Prompt，避免「最近 30 天」被锚到 CURRENT_DATE。"""

from __future__ import annotations

from functools import lru_cache

import psycopg

from .connect import readonly_connection


@lru_cache(maxsize=1)
def data_time_range() -> str:
    """返回数据覆盖区间；查询失败返回空串，不阻断主链路。重新导入数据后需重启进程刷新。"""
    try:
        with readonly_connection() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT MIN(order_purchase_timestamp)::date, MAX(order_purchase_timestamp)::date "
                "FROM orders"
            )
            start, end = cur.fetchone()
    except psycopg.Error:
        return ""
    if not start or not end:
        return ""
    return (
        f"orders.order_purchase_timestamp 覆盖 {start} 至 {end}；"
        f"相对时间（最近 N 天/月、上个月、本季度）一律以数据末日 {end} 为基准"
    )
