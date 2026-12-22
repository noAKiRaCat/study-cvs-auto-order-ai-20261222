"""Audit generated CSVs independently of the generator, without a database."""

import argparse
import csv
from collections import Counter, defaultdict, deque
from datetime import date, timedelta
from itertools import zip_longest
from pathlib import Path


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_master(path, key):
    with path.open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    result = {row[key]: row for row in rows}
    require(len(rows) == len(result), f"Duplicate {key}")
    return result


def verify(root):
    stores = read_master(root / "master/m_store.csv", "store_id")
    products = read_master(root / "master/m_product.csv", "product_id")
    types = Counter(s["store_type"] for s in stores.values())
    require(types == {"OFFICE": 4, "RESIDENTIAL": 4, "STATION": 2}, "Invalid store mix")
    require(len(products) == 30, "Expected 30 products")
    daily = sorted((root / "daily").glob("*.csv"))
    require(len(daily) == 730, "Expected 730 daily files")
    with (root / "history/t_daily_sales.csv").open("rb") as stream:
        header = stream.readline()
        for i, file in enumerate(daily):
            day = date(2025, 1, 1) + timedelta(days=i)
            require(file.stem == day.isoformat(), f"Unexpected date in {file}")
            lines = file.read_bytes().splitlines(keepends=True)
            require(lines[0] == header and len(lines) == 301, f"Invalid daily file {file}")
            body = b"".join(lines[1:])
            require(stream.read(len(body)) == body, f"History differs from {file}")
        require(not stream.read(1), "Extra rows in history")

    # Track one expiry per unit, independently of the generator's lot-based FIFO.
    stock = defaultdict(deque)
    units, samples = Counter(), Counter()
    total_sales = total_waste = stockouts = lost = 0

    def observe(group, qty):
        units[group] += qty
        samples[group] += 1

    with (
        (root / "history/t_daily_sales.csv").open(encoding="utf-8", newline="") as sales,
        (root / "evaluation/demand.csv").open(encoding="utf-8", newline="") as truth,
    ):
        pairs = zip_longest(csv.DictReader(sales), csv.DictReader(truth))
        for i, (row, actual) in enumerate(pairs):
            require(row is not None and actual is not None, "Demand and sales sizes differ")
            index = i // 300
            if i % 300 == 0:
                seen = set()
                day = date.fromisoformat(daily[index].stem)
            sid, pid = row["store_id"], row["product_id"]
            key = (sid, pid)
            label = f"{day} store={sid} product={pid}"
            require(key not in seen and sid in stores and pid in products, label)
            seen.add(key)
            require(row["sales_date"] == day.isoformat() and all(
                row[k] == actual[k] for k in ("sales_date", "store_id", "product_id")), label)
            require(row["is_weekend"] == str(day.weekday() >= 5).lower(), label)
            opening, sold, waste = (int(row[k]) for k in ("stock_start_qty", "sales_qty", "waste_qty"))
            demand, received = int(actual["demand_qty"]), int(actual["received_qty"])
            require(min(opening, sold, waste, demand, received) >= 0, label)
            require(sold == min(demand, opening), f"Sales mismatch {label}")
            require(row["stockout_flag"] == str(demand > opening).lower(), f"Stockout {label}")
            lots = stock[key]
            expiry = index + int(products[pid]["shelf_life_days"]) - 1
            lots.extend([expiry] * received)
            require(len(lots) == opening, f"Opening stock mismatch {label}")
            for _ in range(sold):
                lots.popleft()
            expired = 0
            while lots and lots[0] <= index:
                lots.popleft()
                expired += 1
            require(expired == waste, f"Expiry mismatch {label}")
            total_sales += sold
            total_waste += waste
            stockouts += demand > opening
            lost += demand - sold

            kind = stores[sid]["store_type"]
            if row["is_holiday"] == "false":
                observe(kind + ("_weekend" if day.weekday() >= 5 else "_weekday"), sold)
            if pid == "29":
                observe("rain" if row["weather"] == "RAIN" else "dry", sold)
            else:
                observe("promo" if row["is_promo"] == "true" else "regular", sold)
            high = float(row["temp_max"])
            if high >= 28 or high <= 12:
                category = products[pid]["category"]
                if category == "BEVERAGE":
                    category = "cold_drink" if float(products[pid]["temp_sensitivity"]) > 0 else "hot_drink"
                observe(category + ("_summer" if high >= 28 else "_winter"), sold)

    print(f"PASS 730 days x 10 stores x 30 products | sold={total_sales:,} waste={total_waste:,}")
    print(f"stockout rows={stockouts:,} ({stockouts / 219000:.2%}) | lost units={lost:,}")
    require(stockouts > 0 and total_waste > 0, "Missing stockouts or waste")
    for a, b in [
        ("OFFICE_weekday", "OFFICE_weekend"), ("RESIDENTIAL_weekend", "RESIDENTIAL_weekday"),
        ("cold_drink_summer", "cold_drink_winter"), ("hot_drink_winter", "hot_drink_summer"),
        ("HOT_SNACK_winter", "HOT_SNACK_summer"), ("rain", "dry"), ("promo", "regular"),
    ]:
        x, y = units[a] / samples[a], units[b] / samples[b]
        require(x > y, f"Expected {a} > {b}")
        print(f"Mean sales: {a}={x:.2f} > {b}={y:.2f}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path(__file__).resolve().parents[1] / "data")
    verify(parser.parse_args().data)
