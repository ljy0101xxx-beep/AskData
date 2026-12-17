-- Olist 巴西电商订单库 · 9 张原始表
-- 第一阶段只建原始表；dim_date / dim_region / f_order_daily 属第二阶段。
-- 字段名保持与 Kaggle 原始 CSV 一致（含 products 表里的历史拼写错误），避免导入时需要额外映射。

DROP TABLE IF EXISTS order_reviews;
DROP TABLE IF EXISTS order_payments;
DROP TABLE IF EXISTS order_items;
DROP TABLE IF EXISTS orders;
DROP TABLE IF EXISTS customers;
DROP TABLE IF EXISTS sellers;
DROP TABLE IF EXISTS products;
DROP TABLE IF EXISTS geolocation;
DROP TABLE IF EXISTS category_translation;

CREATE TABLE customers (
    customer_id              text PRIMARY KEY,
    customer_unique_id       text NOT NULL,
    customer_zip_code_prefix integer,
    customer_city            text,
    customer_state           text
);

CREATE TABLE orders (
    order_id                      text PRIMARY KEY,
    customer_id                   text NOT NULL,
    order_status                  text NOT NULL,
    order_purchase_timestamp      timestamp,
    order_approved_at             timestamp,
    order_delivered_carrier_date  timestamp,
    order_delivered_customer_date timestamp,
    order_estimated_delivery_date timestamp
);

CREATE TABLE order_items (
    order_id            text NOT NULL,
    order_item_id       integer NOT NULL,
    product_id          text NOT NULL,
    seller_id           text NOT NULL,
    shipping_limit_date timestamp,
    price               numeric(12, 2),
    freight_value       numeric(12, 2),
    PRIMARY KEY (order_id, order_item_id)
);

CREATE TABLE order_payments (
    order_id             text NOT NULL,
    payment_sequential   integer NOT NULL,
    payment_type         text,
    payment_installments integer,
    payment_value        numeric(12, 2),
    PRIMARY KEY (order_id, payment_sequential)
);

-- review_id 在原始数据里会重复（同一 review_id 可对应多条订单），故使用代理主键。
CREATE TABLE order_reviews (
    review_pk              bigserial PRIMARY KEY,
    review_id              text NOT NULL,
    order_id               text NOT NULL,
    review_score           integer,
    review_comment_title   text,
    review_comment_message text,
    review_creation_date   timestamp,
    review_answer_timestamp timestamp
);

CREATE TABLE sellers (
    seller_id              text PRIMARY KEY,
    seller_zip_code_prefix integer,
    seller_city            text,
    seller_state           text
);

CREATE TABLE products (
    product_id                 text PRIMARY KEY,
    product_category_name      text,
    product_name_lenght        integer,
    product_description_lenght integer,
    product_photos_qty         integer,
    product_weight_g           integer,
    product_length_cm          integer,
    product_height_cm          integer,
    product_width_cm           integer
);

-- 同一邮编前缀有多行（未去重直接 JOIN 会导致行数翻倍）
CREATE TABLE geolocation (
    geolocation_zip_code_prefix integer,
    geolocation_lat             numeric(10, 6),
    geolocation_lng             numeric(10, 6),
    geolocation_city            text,
    geolocation_state           text
);

CREATE TABLE category_translation (
    product_category_name         text PRIMARY KEY,
    product_category_name_english text
);

CREATE INDEX idx_orders_customer ON orders (customer_id);
CREATE INDEX idx_orders_purchase_ts ON orders (order_purchase_timestamp);
CREATE INDEX idx_order_items_order ON order_items (order_id);
CREATE INDEX idx_order_items_product ON order_items (product_id);
CREATE INDEX idx_order_items_seller ON order_items (seller_id);
CREATE INDEX idx_payments_order ON order_payments (order_id);
CREATE INDEX idx_reviews_order ON order_reviews (order_id);
CREATE INDEX idx_customers_unique ON customers (customer_unique_id);
CREATE INDEX idx_sellers_state ON sellers (seller_state);
CREATE INDEX idx_products_category ON products (product_category_name);
CREATE INDEX idx_geolocation_zip ON geolocation (geolocation_zip_code_prefix);
