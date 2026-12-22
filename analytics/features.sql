-- One row at close of business T. All history windows end on T.
-- Only the calendar below refers to T+1. Planned promotions are supplied separately.
WITH rolling AS (
    SELECT sales_date AS as_of_date, sales_date + 1 AS target_date, store_id, product_id,
           sales_qty AS lag_1, lag(sales_qty, 6) OVER series AS lag_7,
           lag(sales_qty, 13) OVER series AS lag_14,
           avg(sales_qty) OVER w7 AS avg_7,
           avg(sales_qty) OVER w30 AS avg_30,
           stddev_pop(sales_qty) OVER w7 AS std_7,
           avg(stockout_flag::INT) OVER w7 AS stockout_rate_7,
           avg(stockout_flag::INT) OVER w30 AS stockout_rate_30,
           avg(waste_qty) OVER w7 AS waste_avg_7,
           stock_start_qty - sales_qty - waste_qty AS closing_stock,
           avg(sales_qty) FILTER (WHERE is_weekend) OVER w30 AS weekend_avg,
           avg(sales_qty) FILTER (WHERE NOT is_weekend AND NOT is_holiday) OVER w30 AS weekday_avg,
           avg(temp_max::DOUBLE) OVER w7 AS temp_avg_7,
           avg((weather = 'RAIN')::INT) OVER w7 AS rain_rate_7,
           temp_max::DOUBLE AS temp_last,
           is_promo::INT AS promo_last,
           count(*) OVER w30 AS history_days
    FROM history
    WINDOW series AS (PARTITION BY store_id, product_id ORDER BY sales_date),
           w7 AS (series ROWS BETWEEN 6 PRECEDING AND CURRENT ROW),
           w30 AS (series ROWS BETWEEN 29 PRECEDING AND CURRENT ROW)
)
SELECT r.* EXCLUDE (weekend_avg, weekday_avg),
       coalesce(weekend_avg / nullif(weekday_avg, 0), 1.0) AS weekend_coef,
       isodow(target_date) AS dow, (isodow(target_date) >= 6)::INT AS weekend,
       (h.mmdd IS NOT NULL)::INT AS holiday,
       sin(2*pi()*dayofyear(target_date)/365.25) AS season_sin,
       cos(2*pi()*dayofyear(target_date)/365.25) AS season_cos,
       s.store_type, p.product_name, p.category, p.shelf_life_days,
       p.temp_sensitivity::DOUBLE AS temp_sensitivity,
       (s.store_type = 'OFFICE')::INT AS office,
       (s.store_type = 'RESIDENTIAL')::INT AS residential
FROM rolling r
JOIN stores s USING (store_id)
JOIN products p USING (product_id)
LEFT JOIN holidays h ON strftime(target_date, '%m-%d') = h.mmdd
WHERE history_days = 30
