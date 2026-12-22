-- A temporary table cannot reference permanent tables. Check master IDs below.
BEGIN;
CREATE TEMP TABLE sales_check (LIKE t_daily_sales INCLUDING ALL) ON COMMIT DROP;
COPY sales_check FROM '/cvs-data/history/t_daily_sales.csv'
    WITH (FORMAT csv, HEADER MATCH, ENCODING 'UTF8');
DO $$
BEGIN
    IF (SELECT count(*) FROM sales_check) <> 219000 THEN
        RAISE EXCEPTION 'Expected 219000 daily sales rows';
    END IF;
    IF EXISTS (
        SELECT FROM sales_check s
        LEFT JOIN m_store st USING (store_id)
        LEFT JOIN m_product p USING (product_id)
        WHERE st.store_id IS NULL OR p.product_id IS NULL
    ) THEN
        RAISE EXCEPTION 'Unknown store or product ID. Run seed.sql first';
    END IF;
END $$;
SELECT min(sales_date) AS first_day, max(sales_date) AS last_day,
       count(DISTINCT sales_date) AS days, count(*) AS rows,
       count(*) FILTER (WHERE stockout_flag) AS stockouts,
       count(*) FILTER (WHERE waste_qty > 0) AS waste_rows
FROM sales_check;
ROLLBACK;
