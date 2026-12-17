"""Schema 向量索引：用 Qwen text-embedding-v3 给每张表建一条向量，问题向量做余弦召回。

索引落盘到 runs/schema_index/index.json，只存表名、向量与 schema 指纹，不含任何密钥。
密钥只从 .env 读，不进 Prompt、不进 Trace、不进日志。
"""

from __future__ import annotations

import hashlib
import json
import math

from ..config import settings
from .loader import Catalog, TableDef

LEXICAL_WEIGHT = 0.3


def table_document(table: TableDef) -> str:
    """把一张表的描述、字段注释、枚举与样例拼成一段可嵌入的文本。"""
    parts = [
        f"表名：{table.name}",
        f"表说明：{table.desc}",
        f"颗粒度：{table.grain}",
        "字段：" + "；".join(f"{column.name}（{column.desc}）" for column in table.columns),
    ]
    for column, values in table.enums.items():
        parts.append(f"枚举 {column}：" + "、".join(values))
    for column, values in table.samples.items():
        parts.append(f"样例 {column}：" + "、".join(str(v) for v in values))
    if table.notes:
        parts.append(f"注意：{table.notes}")
    return "\n".join(parts)


def _fingerprint(catalog: Catalog) -> str:
    payload = {name: table_document(table) for name, table in catalog.tables.items()}
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def embed_texts(texts: list[str]) -> list[list[float]]:
    """批量取向量。失败只抛类型名，绝不把 key 或请求头带进异常文本。"""
    if not settings.embedding_api_key:
        raise RuntimeError("EMBEDDING_API_KEY 未配置：recall 模式需要向量模型，请先写入本地 .env")
    from openai import OpenAI  # 延迟导入，full 模式不需要

    client = OpenAI(api_key=settings.embedding_api_key, base_url=settings.embedding_base_url or None)
    try:
        response = client.embeddings.create(model=settings.embedding_model, input=texts)
    except Exception as exc:
        raise RuntimeError(f"Embedding 调用失败：{type(exc).__name__}") from exc
    return [list(item.embedding) for item in response.data]


def build_index(catalog: Catalog, force: bool = False) -> dict:
    """构建/复用索引。schema.yaml 变了或换了模型才重建，避免每次评测重复花钱。"""
    path = settings.schema_index_dir / "index.json"
    fingerprint = _fingerprint(catalog)
    if not force and path.exists():
        cached = json.loads(path.read_text(encoding="utf-8"))
        if cached.get("fingerprint") == fingerprint and cached.get("model") == settings.embedding_model:
            return cached

    names = list(catalog.tables)
    vectors = embed_texts([table_document(catalog.tables[name]) for name in names])
    index = {
        "model": settings.embedding_model,
        "fingerprint": fingerprint,
        "tables": dict(zip(names, vectors)),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(index), encoding="utf-8")
    return index


def cosine(left: list[float], right: list[float]) -> float:
    if not left or not right or len(left) != len(right):
        return 0.0
    dot = sum(a * b for a, b in zip(left, right))
    norm_left = math.sqrt(sum(a * a for a in left))
    norm_right = math.sqrt(sum(b * b for b in right))
    return dot / (norm_left * norm_right) if norm_left and norm_right else 0.0


def _bigrams(text: str) -> set[str]:
    return {
        text[i : i + 2]
        for i in range(len(text) - 1)
        if "\u4e00" <= text[i] <= "\u9fff" and "\u4e00" <= text[i + 1] <= "\u9fff"
    }


def lexical_score(question: str, document: str) -> float:
    """中文二元组命中率：补 embedding 在短问题上的低区分度，属于混合召回的「关键词」一路。"""
    grams = _bigrams(question)
    if not grams:
        return 0.0
    return sum(1 for gram in grams if gram in document) / len(grams)


def score_tables(question: str, catalog: Catalog) -> list[tuple[str, float]]:
    """按混合分排序返回 (表名, 分数)：向量相似度 + 中文关键词命中 + 列名命中。"""
    index = build_index(catalog)
    question_vector = embed_texts([question])[0]
    lowered = question.lower()
    scored: list[tuple[str, float]] = []
    for name, table in catalog.tables.items():
        vector = index["tables"].get(name) or []
        score = cosine(question_vector, vector) + LEXICAL_WEIGHT * lexical_score(
            question, table_document(table)
        )
        if name.lower() in lowered:
            score += 0.2
        score += 0.05 * sum(1 for column in table.columns if column.name.lower() in lowered)
        scored.append((name, score))
    return sorted(scored, key=lambda item: item[1], reverse=True)
