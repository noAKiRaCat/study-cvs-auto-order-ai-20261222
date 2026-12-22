"""Independently reconcile a single day's exported recommendations with Step 1 CSVs."""
import argparse
import csv
import math
import statistics
from collections import defaultdict
from datetime import date, timedelta
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def read(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def key(row):
    return int(row["store_id"]), int(row["product_id"])


def verify(orders_file, data):
    orders = read(orders_file)
    days = {date.fromisoformat(row["order_date"]) for row in orders}
    if len(days) != 1:
        raise ValueError("Provide a non-empty, single-date export")
    day = days.pop()
    life = {int(row["product_id"]): int(row["shelf_life_days"])
            for row in read(data / "master/m_product.csv")}
    stores = {int(row["store_id"]) for row in read(data / "master/m_store.csv")}
    expected = {(s, p) for s in stores for p in life}
    if len(orders) != len(expected) or {key(r) for r in orders} != expected:
        raise ValueError("Incomplete or duplicate order keys")
    history = defaultdict(list)
    for offset in range(7, 0, -1):
        path = data / "daily" / f"{day - timedelta(days=offset)}.csv"
        rows = read(path)
        if len(rows) != len(expected) or {key(r) for r in rows} != expected:
            raise ValueError(f"Incomplete or duplicate sales keys: {path}")
        for row in rows:
            history[key(row)].append(row)

    errors = []
    for order in orders:
        panel = history[key(order)]
        last = panel[-1]
        sales = [int(r["sales_qty"]) for r in panel]
        shelf = life[key(order)[1]]
        carry = int(last["stock_start_qty"]) - sales[-1] - int(last["waste_qty"])
        cap = Fraction({1: 5, 2: 10}.get(shelf, 20), 100)
        half_sigma = statistics.pstdev(sales) / 2
        for field, demand in (("rule_based_qty", Fraction(sum(sales), 7)),
                              ("ai_recommended_qty", Fraction(order["ai_predicted_sales"]))):
            # Cross-check the cap with exact rational arithmetic, before subtracting whole units.
            capped = math.ceil(demand * (1 + cap))
            buffered = math.ceil(round(float(demand) + half_sigma, 9))
            units = max(0, min(capped, buffered) - (carry if shelf > 1 else 0))
            if units != int(order[field]):
                errors.append(f"{key(order)} {field}: expected {units}, got {order[field]}")
    if errors:
        raise ValueError(f"{len(errors)} quantity errors. First: {errors[0]}")
    print(f"PASS {day}: {len(orders)} unique combinations, {2 * len(orders)} quantities checked")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("orders", type=Path)
    parser.add_argument("--data", type=Path, default=ROOT / "data")
    args = parser.parse_args()
    verify(args.orders, args.data)
