from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path

import duckdb

from scripts.generate import HOLIDAYS
from .config import Settings

SQL = Path(__file__).with_suffix(".sql").read_text(encoding="utf-8")
DAY = timedelta(days=1)
LOOKBACK = 30


class DataError(ValueError):
    """The selected data cannot support the requested cutoff."""


def partitions(settings: Settings) -> dict[date, Path]:
    result = {}
    for path in settings.sales.glob("date=*/sales.parquet"):
        try:
            day = date.fromisoformat(path.parent.name[5:])
        except ValueError as error:
            raise DataError(f"Invalid partition name: {path.parent.name}") from error
        if day in result:
            raise DataError(f"Duplicate partition for {day}")
        result[day] = path
    return result


@contextmanager
def features(settings: Settings, cutoff: date, training: bool = False):
    paths = partitions(settings)
    if cutoff not in paths:
        raise DataError(f"Missing sales partition for {cutoff}")
    start = min(paths) if training else cutoff - (LOOKBACK - 1) * DAY
    files = []
    for i in range((cutoff - start).days + 1):
        day = start + i * DAY
        if day not in paths:
            raise DataError(f"Missing partition {day}. Need consecutive days through {cutoff}")
        files.append(str(paths[day]))
    if len(files) < LOOKBACK:
        raise DataError("At least 30 consecutive days are required")

    with duckdb.connect(config={"threads": 4}) as db:
        for table, name in (("stores", "store"), ("products", "product")):
            master = settings.master / f"m_{name}.csv"
            db.execute(f"CREATE TABLE {table} AS SELECT * FROM read_csv(?, header=true)", [str(master)])
            db.execute(f"ALTER TABLE {table} ADD PRIMARY KEY ({name}_id)")
        db.execute("CREATE TABLE holidays(mmdd VARCHAR PRIMARY KEY)")
        db.executemany("INSERT INTO holidays VALUES (?)", [(f"{m:02}-{d:02}",) for m, d in HOLIDAYS])
        db.execute("""
            CREATE TABLE history AS
            SELECT * FROM read_parquet(?, hive_partitioning=true)
        """, [files])
        expected = db.execute("SELECT count(*) FROM stores CROSS JOIN products").fetchone()[0]
        # A row-based rolling window is valid only for a complete, daily panel.
        bad = db.execute("""
            SELECT "date" FROM history t
            LEFT JOIN stores s USING(store_id) LEFT JOIN products p USING(product_id)
            GROUP BY "date"
            HAVING count(*) <> ? OR count(DISTINCT (t.store_id, t.product_id)) <> ?
                OR count(s.store_id) <> ? OR count(p.product_id) <> ?
                OR bool_or(t.sales_date IS DISTINCT FROM "date"::DATE)
                OR count(t.sales_qty) <> ?
            LIMIT 1
        """, [expected] * 5).fetchone()
        if bad or not expected or db.execute("SELECT count(*) FROM history").fetchone()[0] != len(files) * expected:
            raise DataError(f"Incomplete or invalid store/SKU panel: {bad[0] if bad else 'empty partition'}")
        db.execute("CREATE TEMP TABLE features AS " + SQL)
        yield db


def next_day(settings: Settings, cutoff: date, promos: list[int], store: int | None, product: int | None):
    with features(settings, cutoff) as db:
        valid = {r[0] for r in db.execute("SELECT product_id FROM products").fetchall()}
        if set(promos) - valid:
            raise DataError("Unknown promotion product_id")
        result = db.execute("""
            SELECT * FROM features WHERE as_of_date = ?
              AND store_id = coalesce(?, store_id) AND product_id = coalesce(?, product_id)
            ORDER BY store_id, product_id
        """, [cutoff, store, product])
        names = [c[0] for c in result.description]
        rows = [dict(zip(names, row, strict=True)) for row in result.fetchall()]
    if not rows:
        raise DataError("Unknown store_id or product_id")
    for row in rows:
        row["promo_plan"] = int(row["product_id"] in promos)
    return rows
