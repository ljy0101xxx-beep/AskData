"""Schema 召回的单测：full 模式、中文关键词打分、指标反查、未知模式。

recall 模式的向量调用需要外部 key，评测里覆盖，这里只测纯函数部分。
"""

from __future__ import annotations

import pytest

from app.schema.embed_index import lexical_score, table_document
from app.schema.loader import load_catalog
from app.schema.recall import bind_metric, recall_tables


def test_full_mode_returns_every_table():
    catalog = load_catalog()
    assert recall_tables("随便问一句", catalog, mode="full") == list(catalog.tables)


def test_unknown_mode_raises():
    catalog = load_catalog()
    with pytest.raises(ValueError):
        recall_tables("随便问一句", catalog, mode="bogus")


def test_lexical_score_hits_chinese_keywords():
    catalog = load_catalog()
    reviews = table_document(catalog.tables["order_reviews"])
    payments = table_document(catalog.tables["order_payments"])
    assert lexical_score("差评率最高的州", reviews) > lexical_score("差评率最高的州", payments)
    assert lexical_score("各支付方式的金额", payments) > lexical_score("各支付方式的金额", reviews)


def test_metric_binding_prefers_longer_alias():
    catalog = load_catalog()
    metric = bind_metric("最近三个月各州 GMV 前 5 名", catalog)
    assert metric is not None
    assert metric.name == "销售额"
