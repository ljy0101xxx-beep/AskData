"""Schema 召回。full = 全量 DDL 进 Prompt；recall = 向量召回（Qwen text-embedding-v3）。

recall 模式先按问题向量给每张表打分，取 TopK，再把指标词典命中的表补进来
（指标口径依赖的表不能因为相似度低被丢掉）。
"""

from __future__ import annotations

from ..config import settings
from .loader import Catalog, MetricDef


def recall_tables(question: str, catalog: Catalog, mode: str | None = None) -> list[str]:
    mode = mode or settings.schema_mode
    if mode == "full":
        return list(catalog.tables)
    if mode == "recall":
        from .embed_index import score_tables  # 延迟导入：full 模式不加载 embedding 依赖

        ranked = score_tables(question, catalog)
        chosen = [name for name, _ in ranked[: settings.schema_recall_top_k]]
        if metric := bind_metric(question, catalog):
            for table in metric.tables:
                if table in catalog.tables and table not in chosen:
                    chosen.append(table)
        return chosen
    raise ValueError(f"未知 schema_mode={mode!r}，只支持 full / recall")


def bind_metric(question: str, catalog: Catalog) -> MetricDef | None:
    """指标反查：问题命中别名（含指标名本身）就带出其口径，长别名优先。"""
    lowered = question.lower()
    best: tuple[int, MetricDef] | None = None
    for metric in catalog.metrics:
        for alias in (metric.name, *metric.aliases):
            if alias.lower() in lowered:
                if best is None or len(alias) > best[0]:
                    best = (len(alias), metric)
    return best[1] if best else None
