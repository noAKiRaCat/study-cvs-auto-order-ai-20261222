from datetime import date

import duckdb
import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from analytics.backtest import order_qty, replay
from analytics.config import Settings
from analytics.dashboard import analysis
from analytics.features import DataError
from analytics.model import train
from analytics.operations import Operations, OrderChange


def test_replay_approval_persistence_stale_batch_and_lock(tmp_path, monkeypatch):
    monkeypatch.setenv("CVS_CONSOLE_DB", "replay")
    folder = tmp_path / "orders-test"
    folder.mkdir()
    (folder / "orders.csv").write_text(
        "order_date,store_id,product_id,rule_based_qty,ai_predicted_sales,ai_recommended_qty,"
        "llm_reason_jp,human_final_qty,status\n"
        "2027-01-01,1,1,8,4.3,5,,,DRAFT\n2027-01-01,1,2,9,6,7,,,DRAFT\n")
    (folder / "jobs.csv").write_text(
        "job_execution_id,job_name,target_date,status,records_processed,duration_ms,error_message,started_at\n"
        "9,orderRecommendationJob,2027-01-01,SUCCESS,0,419,,2026-12-22 22:48:46\n")
    cfg = Settings(tmp_path, tmp_path, tmp_path, "test")
    ops = Operations(cfg, folder)
    day = date(2027, 1, 1)
    initial = ops.orders(day)

    def edit(rows, amount, action="approve"):
        items = [dict(store_id=r["store_id"], product_id=r["product_id"], version=r["version"], qty=amount)
                 for r in rows]
        return ops.change(OrderChange(order_date=day, items=items, action=action))

    assert ops.jobs()[0]["records_processed"] == 0
    for bad in (-1, 1.2, True, None):
        with pytest.raises(ValidationError):
            edit(initial, bad)
    edit(initial[1:], 19, "save")
    with pytest.raises(HTTPException) as conflict:
        edit(initial, 3)
    assert conflict.value.status_code == 409
    current = ops.orders(day)
    assert current[0]["status"] == "DRAFT" and current[1]["human_final_qty"] == 19
    edit(current, 0)
    saved = Operations(cfg, folder).orders(day)
    assert all(r["status"] == "APPROVED" and r["human_final_qty"] == 0 for r in saved)
    with pytest.raises(HTTPException):
        edit(saved, 4)
    assert "APPROVED" not in (folder / "orders.csv").read_text()


def test_roi_denominators_and_zero_investment():
    rule = dict(policy="Rule", n=20, sold=90, lost=5, waste=10, stockouts=3, waste_cost=1000, lost_cost=500)
    ai = dict(policy="AI", n=20, sold=94, lost=1, waste=6, stockouts=1, waste_cost=600, lost_cost=100)
    result = analysis([rule, ai], 200)
    assert result["policy"]["Rule"]["waste_rate"] == .1
    assert result["policy"]["AI"]["stockout_rate"] == .05
    assert result["policy"]["AI"]["total"] == 900
    assert result["net"] == 600 and result["roi"] == 3
    assert analysis([rule, ai], 0)["roi"] is None
    assert analysis([rule, ai], 1000)["net"] == -200


def test_step4_quantity_regressions():
    assert order_qty(80/7, 10, 1, 0) == 12
    assert order_qty(8.889, 7.72, 2, 9) == 1
    assert order_qty(20, 16, 7, 30) == 0


def test_holdout_demand_is_not_used_by_model(tmp_path):
    cfg = Settings(tmp_path / "sales", tmp_path / "master", tmp_path / "model", "test")
    cfg.master.mkdir()
    (cfg.master / "m_store.csv").write_text("store_id,store_type\n1,OFFICE\n")
    (cfg.master / "m_product.csv").write_text(
        "product_id,product_name,category,shelf_life_days,temp_sensitivity,cost_price,selling_price\n"
        "1,Rice,ONIGIRI,1,0,50,120\n")
    with duckdb.connect() as db:
        db.execute("""COPY (
            SELECT DATE '2025-01-01'+i::INT AS sales_date,sales_date AS "date",
                   1 AS store_id,1 AS product_id,9 AS sales_qty,9 AS stock_start_qty,0 AS waste_qty,
                   true AS stockout_flag,'SUNNY' AS weather,20 AS temp_max,9 AS temp_min,
                   isodow(sales_date)>=6 AS is_weekend,false AS is_holiday,false AS is_promo
            FROM range(72) r(i)) TO ? (FORMAT PARQUET,PARTITION_BY ("date"))""", [str(cfg.sales)])
    for p in cfg.sales.glob("date=*/data_0.parquet"):
        p.rename(p.with_name("sales.parquet"))
    train(cfg)
    truth = tmp_path / "truth.csv"

    def evaluate(qty):
        with duckdb.connect() as db:
            db.execute("""CREATE TABLE demand AS SELECT DATE '2025-01-01'+i::INT AS sales_date,
                        1 AS store_id,1 AS product_id,? AS demand_qty,9 AS received_qty FROM range(72) r(i)""",
                       [qty])
            db.execute("COPY demand TO ? (FORMAT CSV,HEADER)", [str(truth)])
        result = replay(cfg, 14, truth)
        with duckdb.connect() as db:
            return db.execute("""SELECT count(*),max(trained_through),min(day),sum(forecast),sum(lost)
                                FROM read_parquet(?) WHERE policy='AI'""", [str(result)]).fetchone()
    small = evaluate(10)
    large = evaluate(15)
    assert small[0] == 14 and small[1] < small[2]
    assert small[:4] == large[:4] and large[4] > small[4]
    with pytest.raises(DataError, match="do not match"):
        evaluate(5)
