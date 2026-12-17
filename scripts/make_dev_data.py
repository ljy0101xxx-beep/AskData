"""生成与 Olist 同结构的开发用小样本（不是真实数据）。

用途：在没有 Kaggle CSV 的机器上跑通链路与护栏；真实评测必须换成 Kaggle 原始数据，
因为本脚本只保证列名与口径一致，不保证业务分布真实。种子固定，重跑结果一致。
"""

from __future__ import annotations

import argparse
import csv
import random
from datetime import datetime, timedelta
from pathlib import Path

STATES = ["SP", "RJ", "MG", "PR", "SC", "BA", "DF", "RS"]
CITIES = {"SP": "sao paulo", "RJ": "rio de janeiro", "MG": "belo horizonte", "PR": "curitiba",
          "SC": "florianopolis", "BA": "salvador", "DF": "brasilia", "RS": "porto alegre"}
STATUS_WEIGHTS = [("delivered", 78), ("shipped", 6), ("canceled", 8), ("unavailable", 3), ("invoiced", 5)]
CATEGORIES = [
    ("cama_mesa_banho", "bed_bath_table"),
    ("beleza_saude", "health_beauty"),
    ("esporte_lazer", "sports_leisure"),
    ("moveis_decoracao", "furniture_decor"),
    ("informatica_acessorios", "computers_accessories"),
    ("utilidades_domesticas", "housewares"),
    ("brinquedos", "toys"),
    ("telefonia", "telephony"),
]
PAYMENT_TYPES = [("credit_card", 65), ("boleto", 20), ("voucher", 10), ("debit_card", 5)]


def _fmt(moment: datetime | None) -> str:
    return moment.strftime("%Y-%m-%d %H:%M:%S") if moment else ""


def _weighted(rng: random.Random, pairs: list[tuple[str, int]]) -> str:
    names, weights = zip(*pairs)
    return rng.choices(names, weights=weights, k=1)[0]


def _write(path: Path, header: list[str], rows: list[list]) -> None:
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(header)
        writer.writerows(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description="生成开发用小样本 CSV")
    parser.add_argument("--out", default=str(Path(__file__).resolve().parent.parent / "data" / "raw"))
    parser.add_argument("--orders", type=int, default=240)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    rng = random.Random(args.seed)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    now = datetime.now().replace(microsecond=0)

    seller_ids = [f"seller_{i:04d}" for i in range(1, 31)]
    product_ids = [f"prod_{i:05d}" for i in range(1, 61)]
    person_ids = [f"person_{i:04d}" for i in range(1, 81)]

    sellers = []
    for sid in seller_ids:
        state = rng.choice(STATES)
        sellers.append([sid, rng.randint(1000, 99999), CITIES[state], state])

    products = []
    for pid in product_ids:
        category = rng.choice(CATEGORIES)[0]
        products.append([
            pid, category, rng.randint(20, 60), rng.randint(100, 1500),
            rng.randint(1, 6), rng.randint(200, 12000), rng.randint(10, 60),
            rng.randint(5, 40), rng.randint(10, 40),
        ])

    customers, orders, order_items, payments, reviews = [], [], [], [], []
    for idx in range(1, args.orders + 1):
        order_id = f"order_{idx:06d}"
        customer_id = f"customer_{idx:06d}u"
        person = rng.choice(person_ids)
        state = rng.choice(STATES)
        customers.append([customer_id, person, rng.randint(1000, 99999), CITIES[state], state])

        status = _weighted(rng, STATUS_WEIGHTS)
        purchase = now - timedelta(days=rng.randint(1, 150), hours=rng.randint(0, 23))
        approved = purchase + timedelta(hours=rng.randint(1, 48)) if rng.random() > 0.03 else None
        delivered_carrier = purchase + timedelta(days=rng.randint(2, 7)) if rng.random() > 0.15 else None
        delivered_customer = None
        if status == "delivered" and delivered_carrier:
            delivered_customer = delivered_carrier + timedelta(days=rng.randint(1, 14))
        estimated = purchase + timedelta(days=rng.randint(10, 30))
        orders.append([
            order_id, customer_id, status, _fmt(purchase), _fmt(approved),
            _fmt(delivered_carrier), _fmt(delivered_customer), _fmt(estimated),
        ])

        total = 0.0
        for item_no in range(1, rng.randint(1, 3) + 1):
            price = round(rng.uniform(20, 800), 2)
            freight = round(rng.uniform(0, 60), 2)
            total += price + freight
            order_items.append([
                order_id, item_no, rng.choice(product_ids), rng.choice(seller_ids),
                _fmt(purchase + timedelta(days=rng.randint(1, 5))), f"{price:.2f}", f"{freight:.2f}",
            ])

        remaining = total
        for sequential in range(1, rng.randint(1, 2) + 1):
            value = round(remaining if sequential == 2 else total * rng.uniform(0.4, 1.0), 2)
            remaining = max(round(remaining - value, 2), 0.0)
            payments.append([
                order_id, sequential, _weighted(rng, PAYMENT_TYPES), rng.choice([1, 1, 1, 2, 3, 6]), f"{value:.2f}",
            ])

        for _ in range(rng.choices([0, 1, 1, 1, 2], k=1)[0]):
            score = rng.choices([1, 2, 3, 4, 5], weights=[8, 12, 18, 30, 32], k=1)[0]
            reviews.append([
                f"review_{len(reviews) + 1:06d}", order_id, score, "", "",
                _fmt(purchase + timedelta(days=rng.randint(5, 20))),
                _fmt(purchase + timedelta(days=rng.randint(6, 25))),
            ])

    geolocation = []
    for _ in range(40):
        state = rng.choice(STATES)
        zip_prefix = rng.randint(1000, 99999)
        for _ in range(rng.randint(1, 3)):  # 同一邮编多行，保留「直接 JOIN 会翻倍」的坑
            geolocation.append([
                zip_prefix, f"{rng.uniform(-33.7, 5.2):.6f}", f"{rng.uniform(-73.9, -34.8):.6f}",
                CITIES[state], state,
            ])

    _write(out / "olist_customers_dataset.csv",
           ["customer_id", "customer_unique_id", "customer_zip_code_prefix", "customer_city", "customer_state"], customers)
    _write(out / "olist_orders_dataset.csv",
           ["order_id", "customer_id", "order_status", "order_purchase_timestamp", "order_approved_at",
            "order_delivered_carrier_date", "order_delivered_customer_date", "order_estimated_delivery_date"], orders)
    _write(out / "olist_order_items_dataset.csv",
           ["order_id", "order_item_id", "product_id", "seller_id", "shipping_limit_date", "price", "freight_value"],
           order_items)
    _write(out / "olist_order_payments_dataset.csv",
           ["order_id", "payment_sequential", "payment_type", "payment_installments", "payment_value"], payments)
    _write(out / "olist_order_reviews_dataset.csv",
           ["review_id", "order_id", "review_score", "review_comment_title", "review_comment_message",
            "review_creation_date", "review_answer_timestamp"], reviews)
    _write(out / "olist_sellers_dataset.csv",
           ["seller_id", "seller_zip_code_prefix", "seller_city", "seller_state"], sellers)
    _write(out / "olist_products_dataset.csv",
           ["product_id", "product_category_name", "product_name_lenght", "product_description_lenght",
            "product_photos_qty", "product_weight_g", "product_length_cm", "product_height_cm",
            "product_width_cm"], products)
    _write(out / "olist_geolocation_dataset.csv",
           ["geolocation_zip_code_prefix", "geolocation_lat", "geolocation_lng", "geolocation_city",
            "geolocation_state"], geolocation)
    _write(out / "product_category_name_translation.csv",
           ["product_category_name", "product_category_name_english"], [list(c) for c in CATEGORIES])

    print(f"已生成开发样本 -> {out}（{len(orders)} 订单 / {len(order_items)} 订单行，非真实数据）")


if __name__ == "__main__":
    main()
