"""把 Olist 原始 CSV 导入 Postgres。

支持 Kaggle 原始文件名（olist_*_dataset.csv）与改名后的短文件名。
时间列统一先按文本 COPY，再在库内确认格式；空字符串按 NULL 处理。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import settings

# (表名, 列顺序与 CSV 一致, 候选文件名)
TABLES: list[tuple[str, list[str], list[str]]] = [
    (
        "customers",
        ["customer_id", "customer_unique_id", "customer_zip_code_prefix", "customer_city", "customer_state"],
        ["olist_customers_dataset.csv", "customers.csv"],
    ),
    (
        "orders",
        [
            "order_id",
            "customer_id",
            "order_status",
            "order_purchase_timestamp",
            "order_approved_at",
            "order_delivered_carrier_date",
            "order_delivered_customer_date",
            "order_estimated_delivery_date",
        ],
        ["olist_orders_dataset.csv", "orders.csv"],
    ),
    (
        "order_items",
        ["order_id", "order_item_id", "product_id", "seller_id", "shipping_limit_date", "price", "freight_value"],
        ["olist_order_items_dataset.csv", "order_items.csv"],
    ),
    (
        "order_payments",
        ["order_id", "payment_sequential", "payment_type", "payment_installments", "payment_value"],
        ["olist_order_payments_dataset.csv", "order_payments.csv"],
    ),
    (
        "order_reviews",
        [
            "review_id",
            "order_id",
            "review_score",
            "review_comment_title",
            "review_comment_message",
            "review_creation_date",
            "review_answer_timestamp",
        ],
        ["olist_order_reviews_dataset.csv", "order_reviews.csv"],
    ),
    (
        "sellers",
        ["seller_id", "seller_zip_code_prefix", "seller_city", "seller_state"],
        ["olist_sellers_dataset.csv", "sellers.csv"],
    ),
    (
        "products",
        [
            "product_id",
            "product_category_name",
            "product_name_lenght",
            "product_description_lenght",
            "product_photos_qty",
            "product_weight_g",
            "product_length_cm",
            "product_height_cm",
            "product_width_cm",
        ],
        ["olist_products_dataset.csv", "products.csv"],
    ),
    (
        "geolocation",
        ["geolocation_zip_code_prefix", "geolocation_lat", "geolocation_lng", "geolocation_city", "geolocation_state"],
        ["olist_geolocation_dataset.csv", "geolocation.csv"],
    ),
    (
        "category_translation",
        ["product_category_name", "product_category_name_english"],
        ["product_category_name_translation.csv", "category_translation.csv"],
    ),
]


def _pick_file(raw_dir: Path, candidates: list[str]) -> Path | None:
    for name in candidates:
        path = raw_dir / name
        if path.exists():
            return path
    return None


def _copy(cur: psycopg.Cursor, table: str, columns: list[str], path: Path) -> int:
    sql = f"COPY {table} ({', '.join(columns)}) FROM STDIN WITH (FORMAT csv, HEADER true, NULL '')"
    with cur.copy(sql) as copy, path.open("r", encoding="utf-8", newline="") as fh:
        while chunk := fh.read(1024 * 1024):
            copy.write(chunk)
    return 1


def main() -> None:
    parser = argparse.ArgumentParser(description="导入 Olist CSV 到 Postgres")
    parser.add_argument("--raw-dir", default=str(settings.root_dir / "data" / "raw"))
    parser.add_argument("--truncate", action="store_true", default=True, help="导入前清空目标表（默认开启）")
    parser.add_argument("--no-truncate", dest="truncate", action="store_false")
    args = parser.parse_args()

    raw_dir = Path(args.raw_dir)
    if not raw_dir.exists():
        raise SystemExit(f"数据目录不存在：{raw_dir}")

    missing = [name for name, _, cands in TABLES if _pick_file(raw_dir, cands) is None]
    if missing:
        raise SystemExit(f"以下表缺少 CSV：{', '.join(missing)}；请先放入 {raw_dir}")

    with psycopg.connect(settings.admin_conninfo, autocommit=True) as conn, conn.cursor() as cur:
        if args.truncate:
            cur.execute(
                "TRUNCATE " + ", ".join(t[0] for t in reversed(TABLES)) + " RESTART IDENTITY CASCADE"
            )
        for table, columns, candidates in TABLES:
            path = _pick_file(raw_dir, candidates)
            assert path is not None
            _copy(cur, table, columns, path)
            cur.execute(f"SELECT COUNT(*) FROM {table}")
            print(f"{table:<22} {cur.fetchone()[0]:>8} 行  <- {path.name}")


if __name__ == "__main__":
    main()
