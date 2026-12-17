"""加载 schema.yaml / metrics.yaml，并渲染成 Prompt 用的精简 DDL。"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Iterable

import yaml

from ..config import settings


@dataclass(frozen=True)
class ColumnDef:
    name: str
    type: str
    desc: str


@dataclass(frozen=True)
class TableDef:
    name: str
    desc: str
    grain: str
    columns: tuple[ColumnDef, ...]
    enums: dict[str, list[str]] = field(default_factory=dict)
    samples: dict[str, list[Any]] = field(default_factory=dict)
    notes: str = ""


@dataclass(frozen=True)
class MetricDef:
    name: str
    aliases: tuple[str, ...]
    definition: str
    expr: str
    tables: tuple[str, ...]
    filters: tuple[str, ...] = ()
    default_time_field: str = ""
    note: str = ""

    def prompt_block(self) -> str:
        lines = [
            f"- 指标：{self.name}（别名：{', '.join(self.aliases)}）",
            f"  口径：{self.definition}",
            f"  表达式：{self.expr}",
            f"  涉及表：{', '.join(self.tables)}",
        ]
        if self.filters:
            lines.append(f"  默认过滤：{' AND '.join(self.filters)}")
        if self.default_time_field:
            lines.append(f"  默认时间字段：{self.default_time_field}")
        if self.note:
            lines.append(f"  注意：{self.note}")
        return "\n".join(lines)


@dataclass(frozen=True)
class Catalog:
    database: str
    dialect: str
    tables: dict[str, TableDef]
    metrics: tuple[MetricDef, ...]


@lru_cache(maxsize=1)
def load_catalog() -> Catalog:
    raw_tables = yaml.safe_load(settings.schema_path.read_text(encoding="utf-8"))
    raw_metrics = yaml.safe_load(settings.metrics_path.read_text(encoding="utf-8"))

    tables: dict[str, TableDef] = {}
    for item in raw_tables["tables"]:
        columns = tuple(
            ColumnDef(name=c["name"], type=c.get("type", ""), desc=c.get("desc", ""))
            for c in item["columns"]
        )
        tables[item["name"]] = TableDef(
            name=item["name"],
            desc=item.get("desc", ""),
            grain=item.get("grain", ""),
            columns=columns,
            enums=item.get("enums") or {},
            samples=item.get("samples") or {},
            notes=item.get("notes", ""),
        )

    metrics = tuple(
        MetricDef(
            name=m["name"],
            aliases=tuple(m.get("aliases") or ()),
            definition=m.get("definition", ""),
            expr=m.get("expr", ""),
            tables=tuple(m.get("tables") or ()),
            filters=tuple(m.get("filters") or ()),
            default_time_field=m.get("default_time_field") or "",
            note=m.get("note", ""),
        )
        for m in raw_metrics["metrics"]
    )
    return Catalog(
        database=raw_tables.get("database", ""),
        dialect=raw_tables.get("dialect", "postgres"),
        tables=tables,
        metrics=metrics,
    )


def render_ddl(catalog: Catalog, table_names: Iterable[str]) -> str:
    """渲染成「建表语句 + 中文注释 + 枚举 + 样例」，控制每张表的行数。"""
    blocks: list[str] = []
    for name in table_names:
        table = catalog.tables.get(name)
        if table is None:
            continue
        lines = [f"-- 表 {table.name}：{table.desc}（颗粒度：{table.grain}）", f"CREATE TABLE {table.name} ("]
        for col in table.columns:
            lines.append(f"    {col.name} {col.type},  -- {col.desc}")
        lines.append(");")
        for column, values in table.enums.items():
            lines.append(f"-- 枚举 {column} ∈ ({', '.join(values)})")
        for column, values in table.samples.items():
            rendered = " / ".join(str(v) for v in values)
            lines.append(f"-- 样例 {column}: {rendered}")
        if table.notes:
            lines.append(f"-- 注意：{table.notes}")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)
