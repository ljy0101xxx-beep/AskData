"""G1：AST 解析。只信 AST，不信字符串匹配——正则拦不住大小写、注释与子查询里藏的写操作。"""

from __future__ import annotations

from dataclasses import dataclass

import sqlglot
from sqlglot import exp

SYSTEM_SCHEMAS = {"pg_catalog", "information_schema", "pg_toast", "pg_temp"}
# 只允许只读查询的根节点：SELECT 及其集合运算
SELECT_ROOTS = (exp.Select, exp.Union, exp.Except, exp.Intersect)
# 任何位置出现即拒绝的写/管理类节点
FORBIDDEN_NODES = (
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Drop,
    exp.Create,
    exp.Alter,
    exp.TruncateTable,
    exp.Copy,
    exp.Command,
    exp.Transaction,
    exp.Grant,
    exp.Merge,
    exp.Into,
)


@dataclass(frozen=True)
class GuardResult:
    ok: bool
    code: str = ""
    message: str = ""
    ast: exp.Expression | None = None

    @classmethod
    def allow(cls, ast: exp.Expression) -> "GuardResult":
        return cls(True, ast=ast)


def reject(code: str, message: str) -> GuardResult:
    return GuardResult(False, code=code, message=message)


def parse_single_select(sql: str) -> GuardResult:
    """解析并判断：单条语句、只读 SELECT、不碰系统表。"""
    raw = (sql or "").strip()
    if not raw:
        return reject("empty", "SQL 为空")

    try:
        statements = [s for s in sqlglot.parse(raw, read="postgres") if s is not None]
    except Exception as exc:  # sqlglot 解析失败即视为不可执行
        return reject("syntax", f"SQL 解析失败：{exc}")

    if len(statements) != 1:
        return reject("multi_stmt", f"只允许单条语句，检测到 {len(statements)} 条")

    root = statements[0]
    if not isinstance(root, SELECT_ROOTS):
        return reject("not_select", f"只允许 SELECT，实际是 {type(root).__name__}")

    for node in root.find_all(*FORBIDDEN_NODES):
        return reject("not_select", f"检测到非只读节点：{type(node).__name__}")

    for table in root.find_all(exp.Table):
        schema = (table.db or "").lower()
        if schema in SYSTEM_SCHEMAS:
            return reject("system_table", f"禁止访问系统表：{table.sql(dialect='postgres')}")

    return GuardResult.allow(root)
