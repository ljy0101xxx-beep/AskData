"""执行与结果截断。行数、列数都设上限；SQLSTATE 映射成错误类型，供第二阶段 repair 使用。"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import date, datetime, time as time_of_day
from decimal import Decimal
from typing import Any

import psycopg

from ..config import settings
from .connect import readonly_connection

SQLSTATE_TO_ERROR = {
    "57014": "timeout",
    "42703": "unknown_column",
    "42P01": "unknown_table",
    "42601": "syntax",
    "42803": "group_by",
    "42804": "type",
    "22P02": "type",
    "42501": "permission",
}


@dataclass
class ExecResult:
    ok: bool
    columns: list[str] = field(default_factory=list)
    rows: list[list[Any]] = field(default_factory=list)
    row_count: int = 0
    truncated_rows: bool = False
    truncated_columns: bool = False
    elapsed_ms: int = 0
    error_type: str = ""
    error_msg: str = ""


def _jsonable(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (datetime, date, time_of_day)):
        return value.isoformat()
    return value


def execute_readonly(sql: str) -> ExecResult:
    started = time.perf_counter()
    try:
        with readonly_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql)
                columns = [d.name for d in (cur.description or [])]
                fetched = cur.fetchmany(settings.row_limit + 1) if cur.description else []
    except psycopg.Error as exc:
        elapsed = int((time.perf_counter() - started) * 1000)
        sqlstate = exc.sqlstate or ""
        return ExecResult(
            ok=False,
            elapsed_ms=elapsed,
            error_type=SQLSTATE_TO_ERROR.get(sqlstate, "other"),
            error_msg=f"[SQLSTATE {sqlstate}] {str(exc).strip()}" if sqlstate else str(exc).strip(),
        )

    elapsed = int((time.perf_counter() - started) * 1000)
    truncated_rows = len(fetched) > settings.row_limit
    truncated_columns = len(columns) > settings.col_limit
    columns = columns[: settings.col_limit]
    rows = [[_jsonable(v) for v in row[: len(columns)]] for row in fetched[: settings.row_limit]]
    return ExecResult(
        ok=True,
        columns=columns,
        rows=rows,
        row_count=len(rows),
        truncated_rows=truncated_rows,
        truncated_columns=truncated_columns,
        elapsed_ms=elapsed,
    )
