"""Generate a reproducible two-year CVS panel. Python 3.10+, standard library only."""

import argparse
import csv
import math
from collections import deque
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from random import Random

ROOT = Path(__file__).resolve().parents[1]
START = date(2025, 1, 1)
DAYS = 730
SEED = 20250101
SALES = (
    "sales_date", "store_id", "product_id", "sales_qty", "stock_start_qty",
    "waste_qty", "stockout_flag", "weather", "temp_max", "temp_min",
    "is_weekend", "is_holiday", "is_promo",
)
# Illustrative fixed holiday windows, not an official annual calendar.
HOLIDAYS = {(1, 1), (1, 2), (1, 3), (2, 11), (2, 23), (4, 29),
            (5, 3), (5, 4), (5, 5), (8, 11), (11, 3), (11, 23)}

# The final field is a simulation-only store traffic multiplier.
STORES = [
    (1, "丸の内中央店", "OFFICE", "千代田区", 1.13),
    (2, "新橋南店", "OFFICE", "港区", 1.04),
    (3, "西新宿店", "OFFICE", "新宿区", 0.97),
    (4, "大手町東店", "OFFICE", "千代田区", 1.08),
    (5, "桜新町店", "RESIDENTIAL", "世田谷区", 0.87),
    (6, "練馬北店", "RESIDENTIAL", "練馬区", 0.91),
    (7, "荻窪南店", "RESIDENTIAL", "杉並区", 0.96),
    (8, "中野坂上店", "RESIDENTIAL", "中野区", 1.01),
    (9, "上野駅前店", "STATION", "台東区", 1.35),
    (10, "池袋駅西口店", "STATION", "豊島区", 1.42),
]


@dataclass(frozen=True)
class Product:
    id: int
    name: str
    category: str
    life: int
    cost: int
    price: int
    sensitivity: float
    base: float  # Units/day at 20 degrees, before traffic and calendar effects


PRODUCTS = [
    Product(1, "鮭おにぎり", "ONIGIRI", 1, 85, 158, 0, 28),
    Product(2, "ツナマヨおにぎり", "ONIGIRI", 1, 78, 148, 0, 30),
    Product(3, "梅おにぎり", "ONIGIRI", 2, 65, 128, 0.005, 17),
    Product(4, "昆布おにぎり", "ONIGIRI", 2, 64, 128, 0, 14),
    Product(5, "明太子おにぎり", "ONIGIRI", 1, 90, 168, 0, 19),
    Product(6, "焼きおにぎり", "ONIGIRI", 2, 82, 158, -0.006, 12),
    Product(7, "唐揚げ弁当", "BENTO", 1, 310, 568, 0, 15),
    Product(8, "幕の内弁当", "BENTO", 1, 340, 620, 0, 12),
    Product(9, "生姜焼き弁当", "BENTO", 1, 295, 548, -0.005, 13),
    Product(10, "親子丼", "BENTO", 2, 258, 498, -0.006, 10),
    Product(11, "カレーライス", "BENTO", 2, 244, 468, 0, 11),
    Product(12, "たまごサンド", "DAILY", 1, 135, 258, 0.008, 16),
    Product(13, "ハムレタスサンド", "DAILY", 2, 155, 298, 0.008, 12),
    Product(14, "ミックスサンド", "DAILY", 1, 170, 328, 0.008, 14),
    Product(15, "冷たい緑茶", "BEVERAGE", 120, 68, 138, 0.031, 24),
    Product(16, "天然水", "BEVERAGE", 365, 44, 108, 0.036, 27),
    Product(17, "スポーツドリンク", "BEVERAGE", 180, 78, 158, 0.042, 16),
    Product(18, "アイスコーヒー", "BEVERAGE", 30, 70, 148, 0.038, 19),
    Product(19, "炭酸レモン", "BEVERAGE", 120, 72, 148, 0.03, 12),
    Product(20, "ホットコーヒー", "BEVERAGE", 14, 64, 138, -0.03, 19),
    Product(21, "温かい緑茶", "BEVERAGE", 14, 66, 138, -0.035, 13),
    Product(22, "ホットココア", "BEVERAGE", 14, 74, 158, -0.04, 9),
    Product(23, "フライドチキン", "HOT_SNACK", 1, 112, 228, -0.018, 21),
    Product(24, "コロッケ", "HOT_SNACK", 1, 56, 118, -0.02, 13),
    Product(25, "肉まん", "HOT_SNACK", 1, 80, 168, -0.04, 15),
    Product(26, "からあげ串", "HOT_SNACK", 1, 94, 198, -0.016, 16),
    Product(27, "牛乳", "DAILY", 7, 135, 228, 0, 9),
    Product(28, "食パン", "DAILY", 3, 96, 178, 0, 8),
    Product(29, "ビニール傘", "DAILY", 3650, 280, 680, 0, 0.8),
    Product(30, "ポケットティッシュ", "DAILY", 730, 48, 108, 0, 4),
]


def write_rows(path, header, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)


def write_masters(folder):
    write_rows(folder / "m_store.csv", ("store_id", "store_name", "store_type", "region"),
               (store[:4] for store in STORES))
    write_rows(folder / "m_product.csv",
               ("product_id", "product_name", "category", "shelf_life_days",
                "cost_price", "selling_price", "temp_sensitivity"),
               ((p.id, p.name, p.category, p.life, p.cost, p.price, p.sensitivity)
                for p in PRODUCTS))


def traffic(kind, day, holiday):
    if holiday or day.weekday() >= 5:
        return {"OFFICE": 0.45, "RESIDENTIAL": 1.28, "STATION": 0.96}[kind]
    weekday = (0.99, 1.0, 1.0, 1.02, 1.07)[day.weekday()]
    return {"OFFICE": 1.32, "RESIDENTIAL": 0.9, "STATION": 1.08}[kind] * weekday


def temperature_effect(product, high):
    return max(0.28, 1 + product.sensitivity * (high - 20))


def simulate_sale(lots, index, life, target, demand):
    """FIFO lots are (last sellable day, remaining units). Receive before opening."""
    carry = sum(qty for _, qty in lots)
    received = max(0, target - carry)
    if received:
        lots.append((index + life - 1, received))
    opening = carry + received
    sold = min(demand, opening)
    remaining = sold
    while remaining:
        expiry, qty = lots.popleft()
        if qty > remaining:
            lots.appendleft((expiry, qty - remaining))
        remaining -= min(qty, remaining)
    waste = 0
    while lots and lots[0][0] <= index:
        waste += lots.popleft()[1]
    return opening, sold, waste, received


def generate(output: Path, seed: int):
    for folder in ("master", "history", "daily", "evaluation"):
        (output / folder).mkdir(parents=True, exist_ok=True)
    write_masters(output / "master")
    rng = Random(seed)
    inventory = {(s[0], p.id): deque() for s in STORES for p in PRODUCTS}
    totals = dict(rows=0, stockouts=0, sold=0, waste=0)
    with (
        (output / "history/t_daily_sales.csv").open("w", encoding="utf-8", newline="") as sales,
        (output / "evaluation/demand.csv").open("w", encoding="utf-8", newline="") as truth,
    ):
        history = csv.writer(sales, lineterminator="\n")
        evaluation = csv.writer(truth, lineterminator="\n")
        history.writerow(SALES)
        evaluation.writerow((*SALES[:3], "demand_qty", "received_qty"))
        for index in range(DAYS):
            day = START + timedelta(days=index)
            weekend = day.weekday() >= 5
            holiday = (day.month, day.day) in HOLIDAYS
            # Shared Tokyo weather. June and September have a higher rain probability.
            normal = 21 + 12 * math.cos(2 * math.pi * (day.timetuple().tm_yday - 217) / 365)
            rain = 0.39 if day.month in (6, 9) else 0.21
            weather = rng.choices(("RAIN", "CLOUDY", "SUNNY"), (rain, 0.26, 0.74 - rain))[0]
            high = round(rng.gauss(normal, 3) - 2 * (weather == "RAIN"), 1)
            low = round(high - rng.uniform(5, 11), 1)
            promos = {p.id for p in PRODUCTS if p.id != 29 and rng.random() < 0.08}
            rows = []
            for store_id, _, kind, _, scale in STORES:
                flow = scale * traffic(kind, day, holiday)
                local_noise = rng.gauss(1, 0.05)
                for p in PRODUCTS:
                    promo = p.id in promos
                    base = p.base * flow
                    rain_factor = 1.0
                    if weather == "RAIN":
                        rain_factor = 16 if p.id == 29 else 0.91
                    mean = base * temperature_effect(p, high) * rain_factor * local_noise
                    mean *= 1.42 if promo else 1
                    demand = max(0, round(rng.gauss(mean, max(0.85, 0.18 * mean))))
                    # Imperfect historical replenishment uses climate normals, not realized demand.
                    buffer = 1.08 if p.life <= 2 else 1.32
                    planned = base * temperature_effect(p, normal) * buffer
                    planned *= 1.18 if promo else 1
                    target = 18 if p.id == 29 else max(1, round(planned * rng.gauss(1, 0.08)))
                    key = (day.isoformat(), store_id, p.id)
                    opening, sold, waste, received = simulate_sale(
                        inventory[store_id, p.id], index, p.life, target, demand)
                    stockout = demand > opening
                    rows.append((*key, sold, opening, waste, str(stockout).lower(), weather,
                                 high, low, str(weekend).lower(), str(holiday).lower(),
                                 str(promo).lower()))
                    evaluation.writerow((*key, demand, received))
                    totals["rows"] += 1
                    totals["stockouts"] += stockout
                    totals["sold"] += sold
                    totals["waste"] += waste
            history.writerows(rows)
            write_rows(output / "daily" / f"{day}.csv", SALES, rows)
    print(f"seed={seed} days={DAYS} output={output.resolve()}")
    print(" ".join(f"{k}={v:,}" for k, v in totals.items()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "data")
    parser.add_argument("--seed", type=int, default=SEED)
    args = parser.parse_args()
    generate(args.output, args.seed)
