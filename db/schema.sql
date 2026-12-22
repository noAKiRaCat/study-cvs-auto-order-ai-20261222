BEGIN;

CREATE TABLE IF NOT EXISTS m_store (
    store_id integer PRIMARY KEY CHECK (store_id > 0),
    store_name text NOT NULL CHECK (btrim(store_name) <> ''),
    store_type text NOT NULL CHECK (store_type IN ('OFFICE', 'RESIDENTIAL', 'STATION')),
    region text NOT NULL CHECK (btrim(region) <> '')
);

CREATE TABLE IF NOT EXISTS m_product (
    product_id integer PRIMARY KEY CHECK (product_id > 0),
    product_name text NOT NULL CHECK (btrim(product_name) <> ''),
    category text NOT NULL CHECK (category IN ('ONIGIRI', 'BENTO', 'BEVERAGE', 'HOT_SNACK', 'DAILY')),
    shelf_life_days integer NOT NULL CHECK (shelf_life_days >= 1),
    cost_price numeric(10,2) NOT NULL CHECK (cost_price >= 0),
    selling_price numeric(10,2) NOT NULL CHECK (selling_price > 0),
    temp_sensitivity numeric(6,4) NOT NULL
);

CREATE TABLE IF NOT EXISTS t_daily_sales (
    sales_date date NOT NULL,
    store_id integer NOT NULL REFERENCES m_store,
    product_id integer NOT NULL REFERENCES m_product,
    sales_qty integer NOT NULL CHECK (sales_qty >= 0),
    stock_start_qty integer NOT NULL CHECK (stock_start_qty >= 0),
    waste_qty integer NOT NULL CHECK (waste_qty >= 0),
    stockout_flag boolean NOT NULL,
    weather text NOT NULL CHECK (weather IN ('SUNNY', 'RAIN', 'CLOUDY')),
    temp_max numeric(4,1) NOT NULL,
    temp_min numeric(4,1) NOT NULL,
    is_weekend boolean NOT NULL,
    is_holiday boolean NOT NULL,
    is_promo boolean NOT NULL,
    PRIMARY KEY (sales_date, store_id, product_id),
    CHECK (sales_qty + waste_qty <= stock_start_qty),
    CHECK (NOT stockout_flag OR sales_qty = stock_start_qty),
    CHECK (temp_max >= temp_min),
    CHECK (is_weekend = (extract(isodow FROM sales_date) >= 6))
);
CREATE INDEX IF NOT EXISTS idx_sales_store_product_date
    ON t_daily_sales (store_id, product_id, sales_date);

CREATE TABLE IF NOT EXISTS t_order_recommendation (
    order_date date NOT NULL,
    store_id integer NOT NULL REFERENCES m_store,
    product_id integer NOT NULL REFERENCES m_product,
    rule_based_qty integer NOT NULL CHECK (rule_based_qty >= 0),
    ai_predicted_sales numeric(12,3) NOT NULL CHECK (ai_predicted_sales >= 0),
    ai_recommended_qty integer NOT NULL CHECK (ai_recommended_qty >= 0),
    llm_reason_jp text,
    human_final_qty integer CHECK (human_final_qty >= 0),
    status text NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT', 'APPROVED')),
    PRIMARY KEY (order_date, store_id, product_id),
    CHECK (status <> 'APPROVED' OR human_final_qty IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS idx_order_review
    ON t_order_recommendation (store_id, order_date) WHERE status = 'DRAFT';

CREATE TABLE IF NOT EXISTS t_batch_job_log (
    job_execution_id bigint PRIMARY KEY,
    job_name text NOT NULL CHECK (btrim(job_name) <> ''),
    target_date date NOT NULL,
    status text NOT NULL DEFAULT 'RUNNING' CHECK (status IN ('RUNNING', 'SUCCESS', 'FAILED')),
    records_processed bigint NOT NULL DEFAULT 0 CHECK (records_processed >= 0),
    duration_ms bigint CHECK (duration_ms >= 0),
    error_message text,
    started_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_batch_log_date_job
    ON t_batch_job_log (target_date, job_name, started_at DESC);

COMMIT;
