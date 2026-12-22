-- Load only the master data. Daily sales belong to the Batch ETL.
BEGIN;
CREATE TEMP TABLE store_input (LIKE m_store INCLUDING ALL) ON COMMIT DROP;
CREATE TEMP TABLE product_input (LIKE m_product INCLUDING ALL) ON COMMIT DROP;

COPY store_input FROM '/cvs-data/master/m_store.csv'
    WITH (FORMAT csv, HEADER MATCH, ENCODING 'UTF8');
COPY product_input FROM '/cvs-data/master/m_product.csv'
    WITH (FORMAT csv, HEADER MATCH, ENCODING 'UTF8');

INSERT INTO m_store SELECT * FROM store_input
ON CONFLICT (store_id) DO UPDATE SET
    store_name = EXCLUDED.store_name,
    store_type = EXCLUDED.store_type,
    region = EXCLUDED.region;

INSERT INTO m_product SELECT * FROM product_input
ON CONFLICT (product_id) DO UPDATE SET
    product_name = EXCLUDED.product_name,
    category = EXCLUDED.category,
    shelf_life_days = EXCLUDED.shelf_life_days,
    cost_price = EXCLUDED.cost_price,
    selling_price = EXCLUDED.selling_price,
    temp_sensitivity = EXCLUDED.temp_sensitivity;
COMMIT;
