"""Read APIs for the Angular console. Historical evaluation is separate from /predict."""
from datetime import date, timedelta

import duckdb
from fastapi import APIRouter, HTTPException, Query, Request

from .config import Settings
from .features import partitions
from .operations import Operations, OrderChange, read_csv


def records(result):
    cols = [d[0] for d in result.description]
    return [dict(zip(cols, r, strict=True)) for r in result.fetchall()]


def analysis(costs, investment):
    policy = {}
    for name in ("Rule", "AI"):
        rows = [row for row in costs if row["policy"] == name]
        totals = {key: sum(row[key] for row in rows)
                  for key in ("sold", "lost", "waste", "stockouts", "n", "waste_cost", "lost_cost")}
        totals["waste_rate"] = totals["waste"] / max(totals["sold"] + totals["waste"], 1)
        totals["stockout_rate"] = totals["stockouts"] / max(totals["n"], 1)
        totals["loss"] = float(totals["waste_cost"] + totals["lost_cost"])
        totals["total"] = totals["loss"] + (investment if name == "AI" else 0)
        policy[name] = totals
    net = policy["Rule"]["total"] - policy["AI"]["total"]
    return {"policy": policy, "daily": costs, "investment": investment, "net": net,
            "roi": net / investment if investment else None}


def router(settings: Settings, operations=None):
    api = APIRouter(prefix="/manage", tags=["console"])
    ops = operations or Operations(settings)
    backtest = settings.artifacts / "backtest.parquet"

    @api.get("/context")
    def context():
        dates = sorted(partitions(settings))
        order_days = ops.dates()
        period = None
        if backtest.is_file():
            with duckdb.connect() as db:
                period = records(db.execute("""SELECT min(day) AS first_day, max(day) AS last_day,
                    min(trained_through) AS trained_through FROM read_parquet(?)""", [str(backtest)]))[0]
        return {"stores": read_csv(settings.master / "m_store.csv"),
                "products": read_csv(settings.master / "m_product.csv"),
                "dates": dates, "order_dates": order_days, "mode": ops.mode,
                "source": settings.source, "snapshot": ops.folder.name if ops.folder else None, "period": period}

    @api.get("/jobs")
    def jobs():
        return ops.jobs()

    @api.get("/orders")
    def orders(day: date):
        return ops.orders(day)

    @api.post("/orders")
    def change_order(body: OrderChange, request: Request):
        if request.headers.get("x-cvs-console") != "1":
            raise HTTPException(403, "请从本地管理台提交")
        return ops.change(body)

    @api.get("/sales")
    def sales(end: date, days: int = Query(ge=1, le=90), store_id: int = 0, product_id: int = 0):
        first = end - timedelta(days=days-1)
        paths = partitions(settings)
        files = [str(p) for day, p in paths.items() if first - timedelta(days=days) <= day <= end]
        if end not in paths:
            raise HTTPException(422, "此日期没有销售分区")
        with duckdb.connect(config={"threads": 4}) as db:
            db.execute("""CREATE TEMP TABLE facts AS SELECT s.sales_date, s.product_id, p.category,
                       s.sales_qty, s.stock_start_qty AS opening, s.waste_qty, s.stockout_flag::INT AS outage,
                       s.stock_start_qty - s.sales_qty - s.waste_qty AS remaining,
                       s.sales_qty * p.selling_price AS revenue
                       FROM read_parquet(?,hive_partitioning=false) s
                       JOIN read_csv(?,header=true) p USING (product_id)
                       WHERE (?=0 OR store_id=?) AND (?=0 OR s.product_id=?)""",
                       [files, str(settings.master / "m_product.csv"), store_id, store_id, product_id, product_id])
            aggregate = """sum(sales_qty) AS sold,sum(opening) AS opening,sum(remaining) AS remaining,
                          sum(revenue) AS revenue,sum(waste_qty) AS waste,avg(outage) AS stockout_rate"""
            daily = records(db.execute(f"SELECT sales_date AS day,{aggregate} FROM facts GROUP BY 1 ORDER BY 1"))
            products = records(db.execute(f"""SELECT product_id,category,{aggregate},
                    sum(remaining) FILTER (WHERE sales_date=?) AS closing
                    FROM facts WHERE sales_date>=? GROUP BY 1,2 ORDER BY sold DESC,product_id""", [end, first]))
            return {"daily": daily, "products": products, "first": first, "end": end}

    def need_backtest():
        if not backtest.exists():
            raise HTTPException(409, "请先在项目根目录运行 python -m analytics.backtest")

    @api.get("/prediction")
    def prediction(store_id: int, product_id: int, days: int = Query(ge=1, le=90)):
        need_backtest()
        with duckdb.connect() as db:
            return records(db.execute("""SELECT day,observed,forecast FROM read_parquet(?)
                    WHERE policy='AI' AND store_id=? AND product_id=?
                    ORDER BY day DESC LIMIT ?""", [str(backtest), store_id, product_id, days]))[::-1]

    @api.get("/comparison")
    def comparison(days: int = Query(ge=1, le=90), store_id: int = 0,
                   investment: int = Query(default=50000, ge=0, le=100000000)):
        need_backtest()
        with duckdb.connect() as db:
            costs = records(db.execute("""
                WITH res AS (SELECT * FROM read_parquet(?))
                SELECT day,policy,sum(sold) sold,sum(waste) waste,sum(lost) lost,sum((lost>0)::INT) stockouts,
                       count(*) n,sum(waste_cost) waste_cost,sum(lost_cost) lost_cost
                FROM res WHERE (?=0 OR store_id=?) AND day > (SELECT max(day) FROM res)-?::INT
                GROUP BY day,policy ORDER BY day,policy""", [str(backtest), store_id, store_id, days]))
        if not costs:
            raise HTTPException(404, "没有该门店的评估结果")
        return analysis(costs, investment)

    return api
