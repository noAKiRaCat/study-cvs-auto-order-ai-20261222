import asyncio
from datetime import date

import duckdb
import httpx
import pytest

from analytics.api import create_app
from analytics.config import Settings
from analytics.features import DAY, DataError, next_day
from analytics.model import COLUMNS, train


FIRST = date(2025, 1, 1)
T = FIRST + 74 * DAY


@pytest.fixture
def dataset(tmp_path):
    cfg = Settings(tmp_path / "sales", tmp_path / "master", tmp_path / "models", "test")
    cfg.master.mkdir()
    (cfg.master / "m_store.csv").write_text("store_id,store_type\n1,OFFICE\n2,STATION\n")
    (cfg.master / "m_product.csv").write_text(
        "product_id,product_name,category,shelf_life_days,temp_sensitivity\n"
        "1,rice,ONIGIRI,1,0.0\n2,water,BEVERAGE,120,0.03\n")
    with duckdb.connect() as db:
        db.execute("""
            COPY (
              SELECT DATE '2025-01-01' + i::INT AS sales_date,
                     sales_date AS "date", store_id, product_id,
                     i + 1 + 100*(store_id-1) + 200*(product_id-1) AS sales_qty,
                     sales_qty + 1 AS stock_start_qty, 1 AS waste_qty,
                     false AS stockout_flag, 'SUNNY' AS weather, i::DOUBLE AS temp_max,
                     0 AS temp_min, isodow(sales_date)>=6 AS is_weekend,
                     false AS is_holiday, i%3=0 AS is_promo
              FROM range(76) d(i), range(1,3) s(store_id), range(1,3) p(product_id)
            ) TO ? (FORMAT PARQUET, PARTITION_BY ("date"))
        """, [str(cfg.sales)])
    for path in cfg.sales.glob("date=*/data_0.parquet"):
        path.rename(path.with_name("sales.parquet"))
    return cfg


def test_causal_rolling_features_and_no_future_io(dataset):
    row, = next_day(dataset, T, [1], 1, 1)
    assert row["target_date"] == T + DAY
    assert (row["lag_1"], row["lag_7"], row["avg_7"], row["avg_30"]) == (75, 69, 72, 60.5)
    assert row["temp_avg_7"] == 71 and row["promo_plan"] == 1
    assert row["stockout_rate_30"] == 0 and row["closing_stock"] == 0
    # A damaged future partition must be irrelevant for both fitting and inference at T.
    (dataset.sales / f"date={T + DAY}/sales.parquet").write_bytes(b"future")
    assert next_day(dataset, T, [1], 1, 1) == [row]
    assert train(dataset, T, 7)["rows"] == 45 * 4
    assert "actual_sales" not in COLUMNS


def test_missing_days_and_partial_panel_fail_closed(dataset):
    path = dataset.sales / f"date={T - DAY}/sales.parquet"
    backup = path.rename(path.with_suffix(".bak"))
    with pytest.raises(DataError, match="Missing partition"):
        next_day(dataset, T, [], None, None)
    with duckdb.connect() as db:
        db.execute("CREATE TABLE partial AS SELECT * FROM read_parquet(?, hive_partitioning=false) LIMIT 3",
                   [str(backup)])
        db.execute("COPY partial TO ? (FORMAT PARQUET)", [str(path)])
    with pytest.raises(DataError, match="panel"):
        next_day(dataset, T, [], None, None)


def test_api_training_cutoff_persistence_and_batch(dataset):
    async def run():
        transport = httpx.ASGITransport(app=create_app(dataset))
        body = {"as_of_date": str(T)}
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            assert (await client.get("/health")).json()["partitions"] == 76
            assert (await client.post("/predict", json=body)).status_code == 409
            assert (await client.post("/train", json={**body, "validation_days": 40})).status_code == 422
            response = await client.post("/train", json={**body, "validation_days": 7})
            assert response.status_code == 200
            meta = response.json()
            assert meta["rows"] == 45 * 4 and meta["validation"]["rows"] == 7 * 4
            assert meta["validation"]["fit_rows"] == 38 * 4
            assert (await client.get("/model")).json() == meta
            assert (await client.post("/predict", json={"as_of_date": str(T - DAY)})).status_code == 409
            invalid = await client.post("/predict", json={**body, "promo_product_ids": [999]})
            assert invalid.status_code == 422
            partial = await client.post("/features", json={**body, "product_id": 1})
            assert len(partial.json()) == 2
        # A fresh app can reuse the model on the next closed day.
        transport = httpx.ASGITransport(app=create_app(dataset))
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            res = await client.post("/predict", json={"as_of_date": str(T + DAY), "promo_product_ids": [2]})
            assert res.status_code == 200
            forecast = res.json()
            assert forecast["trained_through"] == str(T) and forecast["target_date"] == str(T + 2 * DAY)
            assert len(forecast["items"]) == 4
            assert all(i["ai_predicted_sales"] >= 0 and i["is_promo"] == (i["product_id"] == 2)
                       for i in forecast["items"])
    asyncio.run(run())
