"""FastAPI 入口：/health /ask /schema + 演示页。评测脚本与演示页都走同一套接口。"""

from __future__ import annotations

import uuid
from typing import Any, Literal

import psycopg
from fastapi import FastAPI
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .config import settings
from .db.connect import readonly_connection
from .graph.build import graph
from .schema.loader import load_catalog
from .trace import node_latency, write_trace

app = FastAPI(title="AskData · Text-to-SQL Agent", version="0.1.0")


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=500)
    max_repair: int = Field(default=2, ge=0, le=2)  # 第二阶段启用，接口先对齐契约
    return_sql: bool = True


class AskResponse(BaseModel):
    qid: str
    status: Literal["ok", "refused", "failed"]
    sql: str | None = None
    sql_history: list[str] = Field(default_factory=list)
    columns: list[str] = Field(default_factory=list)
    rows: list[list[Any]] = Field(default_factory=list)
    row_count: int = 0
    truncated: bool = False
    used_tables: list[str] = Field(default_factory=list)
    metric_def: str | None = None
    assumptions: list[str] = Field(default_factory=list)
    reason: str | None = None
    error_type: str | None = None
    retry_count: int = 0
    latency_ms: dict[str, float] = Field(default_factory=dict)
    usage: dict[str, int] = Field(default_factory=dict)
    chart: dict[str, Any] | None = None
    conclusion: str | None = None


@app.get("/health")
def health() -> dict[str, str]:
    try:
        with readonly_connection() as conn, conn.cursor() as cur:
            cur.execute("SELECT 1")
    except psycopg.Error as exc:
        return {"status": "degraded", "db": f"{type(exc).__name__}: {exc}".strip()}
    return {"status": "ok", "db": "ok", "schema_mode": settings.schema_mode}


@app.get("/schema")
def schema_overview() -> dict[str, Any]:
    catalog = load_catalog()
    return {
        "database": catalog.database,
        "tables": [
            {"name": t.name, "desc": t.desc, "grain": t.grain, "columns": len(t.columns)}
            for t in catalog.tables.values()
        ],
        "metrics": [{"name": m.name, "aliases": list(m.aliases), "definition": m.definition} for m in catalog.metrics],
    }


@app.get("/", include_in_schema=False)
def demo_page() -> FileResponse:
    """演示页：单文件静态 HTML，直接调用 /ask，不引入前端框架与构建链。"""
    return FileResponse(settings.root_dir / "app" / "static" / "index.html")


@app.post("/ask", response_model=AskResponse)
def ask(request: AskRequest) -> AskResponse:
    qid = uuid.uuid4().hex[:12]
    try:
        state = graph.invoke({"question": request.question, "retry_count": 0, "llm_calls": 0})
    except Exception as exc:  # 图内未预期异常也不返回裸 500，保留可解释失败
        state = {
            "status": "failed",
            "error_type": "internal",
            "error_msg": f"{type(exc).__name__}: {exc}",
            "refuse_reason": "系统内部错误，请稍后重试。",
            "trace": [],
        }

    response = _to_response(qid, request, state)
    write_trace(
        {
            "qid": qid,
            "question": request.question,
            "status": response.status,
            "tables": state.get("tables", []),
            "metric": state.get("metric_name"),
            "sql_history": response.sql_history,
            "sql_final": state.get("sql"),
            "used_tables": response.used_tables,
            "error_type": response.error_type,
            "guard_code": state.get("guard_code"),
            "verify_reason": state.get("verify_reason"),
            "explain_cost": state.get("explain_cost"),
            "error_msg": state.get("error_msg"),
            "row_count": response.row_count,
            "retry_count": response.retry_count,
            "latency_ms": response.latency_ms,
            "usage": response.usage,
            "trace": state.get("trace", []),
        }
    )
    return response


def _to_response(qid: str, request: AskRequest, state: dict) -> AskResponse:
    status = state.get("status") or "failed"
    return AskResponse(
        qid=qid,
        status=status,
        sql=(state.get("sql") if request.return_sql else None),
        sql_history=state.get("sql_history", []),
        columns=state.get("columns", []),
        rows=state.get("rows", []),
        row_count=state.get("row_count", 0),
        truncated=bool(state.get("truncated_rows") or state.get("truncated_columns")),
        used_tables=state.get("used_tables", []),
        metric_def=state.get("metric_def"),
        assumptions=state.get("assumptions", []),
        reason=state.get("refuse_reason"),
        error_type=state.get("error_type"),
        retry_count=state.get("retry_count", 0),
        latency_ms=node_latency(state.get("trace", [])),
        usage=state.get("usage", {}),
        chart=state.get("chart"),
        conclusion=state.get("conclusion"),
    )


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app.main:app", host="127.0.0.1", port=8000, reload=False)
