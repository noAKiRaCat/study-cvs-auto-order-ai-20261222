CREATE TABLE IF NOT EXISTS t_sales_stage (
    execution_id bigint NOT NULL,
    LIKE t_daily_sales INCLUDING CONSTRAINTS,
    PRIMARY KEY (execution_id, store_id, product_id),
    FOREIGN KEY (store_id) REFERENCES m_store,
    FOREIGN KEY (product_id) REFERENCES m_product
);
