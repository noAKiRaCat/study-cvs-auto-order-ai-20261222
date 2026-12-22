"""Isolated holdout backtest. Demand truth is opened only after all forecasts are fixed."""
from collections import defaultdict, deque
import csv
from datetime import timedelta
from math import ceil
from pathlib import Path
from tempfile import TemporaryDirectory

import duckdb
import numpy as np

from scripts.generate import simulate_sale
from .config import ROOT, Settings
from .features import DataError, partitions
from .model import COLUMNS, THREADS, fit


def order_qty(forecast, sigma, life, carry):
    cap = {1: .05, 2: .10}.get(life, .20)
    safety = min(.5 * sigma, cap * forecast)
    return max(0, ceil(round(forecast + safety, 9)) - (0 if life == 1 else carry))


def replay(settings: Settings, horizon=90, truth: Path = ROOT / "data/evaluation/demand.csv"):
    paths = partitions(settings)
    if not paths:
        raise DataError("Run Step 2 before backtesting")
    end = max(paths)
    snapshot = settings.artifacts / f"features-{end}.parquet"
    if not snapshot.exists():
        raise DataError("Run python -m analytics.train for the latest partition first")
    with duckdb.connect(config={"threads": 4}) as db:
        db.execute("CREATE TABLE samples AS FROM read_parquet(?)", [str(snapshot)])
        days = db.execute("SELECT count(DISTINCT target_date) FROM samples").fetchone()[0]
        horizon = min(horizon, days - 14)
        if horizon < 1:
            raise DataError("Insufficient history")
        start = end - timedelta(days=horizon-1)
        values = db.execute("SELECT " + ",".join(COLUMNS) + """, actual_sales,
                target_date >= ? AS holdout FROM samples ORDER BY target_date,store_id,product_id
                """, [start]).fetchnumpy()
        x = np.column_stack([values[name] for name in COLUMNS]).astype(np.float32)
        holdout = values["holdout"]
        booster = fit(x[~holdout], values["actual_sales"][~holdout])
        matrix = x[holdout]
        matrix[:, COLUMNS.index("promo_plan")] = 0
        forecasts = np.round(booster.predict(matrix, num_threads=THREADS), 3)
        db.execute("CREATE TABLE products AS FROM read_csv(?,header=true)", [str(settings.master / "m_product.csv")])
        db.execute("CREATE TABLE sales AS FROM read_parquet(?, hive_partitioning=false)",
                   [[str(path) for path in paths.values()]])
        db.execute("CREATE TABLE truth AS FROM read_csv(?,header=true)", [str(truth)])
        # Refuse mismatched seeds, duplicate or missing truth, even when sales are censored.
        missing, total, unique, invalid = db.execute("""
            SELECT count(*) FILTER (WHERE demand_qty IS NULL OR received_qty IS NULL),
                   count(*), count(DISTINCT (sales_date, store_id, product_id)),
                   count(*) FILTER (WHERE sales_qty<>least(demand_qty,stock_start_qty)
                       OR stockout_flag<>(demand_qty>stock_start_qty) OR received_qty<0)
            FROM sales LEFT JOIN truth USING(sales_date,store_id,product_id)
        """).fetchone()
        if missing or total != unique or invalid:
            raise DataError("Evaluation demand and sales do not match")
        # Reconstruct the age of remaining lots at the start using actual FIFO receipts.
        initial = defaultdict(deque)
        for day, store, sku, life, demand, received, opening, sold, waste in db.execute("""
            SELECT sales_date,store_id,product_id,shelf_life_days,demand_qty,received_qty,
                   stock_start_qty,sales_qty,waste_qty
            FROM sales JOIN truth USING(sales_date,store_id,product_id) JOIN products USING(product_id)
            WHERE sales_date < ? ORDER BY sales_date
        """, [start]).fetchall():
            lots = initial[store, sku]
            actual = simulate_sale(lots, (day-start).days, life, opening, demand)
            if actual != (opening, sold, waste, received):
                raise DataError("History must start with the same initial stock as the demand file")
        inputs = db.execute("""
            SELECT target_date, s.store_id, s.product_id, s.shelf_life_days,
                   avg_7, std_7, actual_sales, demand_qty, cost_price, selling_price
            FROM samples s JOIN truth t ON t.sales_date=s.target_date AND t.store_id=s.store_id
                   AND t.product_id=s.product_id
            JOIN products p ON p.product_id=s.product_id
            WHERE target_date>=? ORDER BY target_date,s.store_id,s.product_id
        """, [start]).fetchall()
        rows = []
        for policy in ("Rule", "AI"):
            stock = {key: deque(lots) for key, lots in initial.items()}
            for data, ai in zip(inputs, forecasts, strict=True):
                day, store, sku, life, avg, sigma, observed, demand, cost, price = data
                lots = stock[store, sku]
                carry = sum(q for _, q in lots)
                forecast = float(ai) if policy == "AI" else avg
                qty = order_qty(forecast, sigma, life, carry)
                _, sold, waste, _ = simulate_sale(lots, (day-start).days, life, carry + qty, demand)
                lost = demand - sold
                rows.append((day, store, sku, policy, forecast, observed, qty, sold, waste, lost,
                             waste * cost, lost * (price - cost), start - timedelta(days=1)))
        db.execute("""CREATE TABLE results(
            day DATE, store_id INT, product_id INT, policy VARCHAR, forecast DOUBLE, observed INT,
            ordered INT, sold INT, waste INT, lost INT, waste_cost DECIMAL(16,2),
            lost_cost DECIMAL(16,2), trained_through DATE)""")
        output = settings.artifacts / "backtest.parquet"
        with TemporaryDirectory(dir=settings.artifacts) as tmp:
            bulk = Path(tmp) / "input.csv"
            with bulk.open("w", newline="", encoding="utf-8") as stream:
                csv.writer(stream).writerows(rows)
            db.execute("COPY results FROM ? (FORMAT CSV, HEADER false)", [str(bulk)])
            file = Path(tmp) / output.name
            db.execute("COPY results TO ? (FORMAT PARQUET, COMPRESSION ZSTD)", [str(file)])
            file.replace(output)
        print(f"{start} to {end}, {len(rows)} policy rows: {output}")
        print(db.execute("""SELECT policy,sum(waste_cost),sum(lost_cost),sum(waste_cost+lost_cost)
                            FROM results GROUP BY policy""").fetchall())
        return output


if __name__ == "__main__":
    replay(Settings.load())
