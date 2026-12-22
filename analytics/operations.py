"""Store operations. PostgreSQL in normal use, isolated durable copy for the CSV replay."""
import csv
import hashlib
import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from threading import Lock
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field, PositiveInt

from .config import ROOT, Settings


class Edit(BaseModel):
    store_id: PositiveInt
    product_id: PositiveInt
    version: str
    qty: int = Field(strict=True, ge=0, le=2147483647)


class OrderChange(BaseModel):
    order_date: date
    action: Literal["save", "approve"]
    items: list[Edit] = Field(min_length=1, max_length=500)


def version(row):
    encoded = json.dumps(row, sort_keys=True, default=str).encode()
    return hashlib.sha256(encoded).hexdigest()[:24]


def read_csv(file: Path):
    with file.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def postgres():
    import psycopg
    from psycopg.rows import dict_row
    env = ROOT / ".env"
    defaults = {}
    if env.is_file():
        for line in env.read_text(encoding="utf-8-sig").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                defaults[k.strip()] = v.strip().strip("\"'")
    try:
        return psycopg.connect(host=os.getenv("POSTGRES_HOST", "127.0.0.1"),
                               port=os.getenv("POSTGRES_PORT", defaults.get("POSTGRES_PORT", "55432")),
                               dbname="cvs", user="cvs", connect_timeout=3, row_factory=dict_row,
                               password=os.getenv("POSTGRES_PASSWORD", defaults.get("POSTGRES_PASSWORD", "")))
    except psycopg.OperationalError as e:
        raise HTTPException(503, "无法连接 PostgreSQL，请检查 Docker 和 .env 配置") from e


class Operations:
    def __init__(self, cfg: Settings, replay_dir=None):
        self.mode = os.getenv("CVS_CONSOLE_DB", "replay" if cfg.source == "replay" else "postgres")
        if self.mode not in ("postgres", "replay"):
            raise ValueError("CVS_CONSOLE_DB must be postgres or replay")
        self.demo = self.mode == "replay"
        self.folder = replay_dir
        self.lock = Lock()
        self.file = None

    def _init_replay(self):
        with self.lock:
            if self.file:
                return
            folder = self.folder
            if folder is None:
                candidates = [p for p in (ROOT / "batch/target").glob("orders-*")
                              if (p / "orders.csv").is_file() and (p / "jobs.csv").is_file()]
                if not candidates:
                    raise HTTPException(503, "未找到发注快照，请先运行 Step 4 OrderReplayIT")
                folder = max(candidates, key=lambda p: (p / "orders.csv").stat().st_mtime)
            directory = ROOT / "data/console" if not self.folder else folder
            directory.mkdir(parents=True, exist_ok=True)
            file = directory / (folder.name + ".sqlite3")
            db = sqlite3.connect(file)
            try:
                db.execute("BEGIN IMMEDIATE")
                if not db.execute("SELECT 1 FROM sqlite_master WHERE name='t_order_recommendation'").fetchone():
                    db.execute("""CREATE TABLE t_order_recommendation(
                        order_date TEXT,store_id INTEGER,product_id INTEGER,rule_based_qty INTEGER,
                        ai_predicted_sales REAL,ai_recommended_qty INTEGER,llm_reason_jp TEXT,
                        human_final_qty INTEGER,status TEXT,PRIMARY KEY(order_date,store_id,product_id))""")
                    db.execute("""CREATE TABLE t_batch_job_log(
                        job_execution_id INTEGER PRIMARY KEY,job_name TEXT,target_date TEXT,status TEXT,
                        records_processed INTEGER,duration_ms INTEGER,error_message TEXT,started_at TEXT)""")
                    for name, table in (("orders", "t_order_recommendation"), ("jobs", "t_batch_job_log")):
                        cols = [r[1] for r in db.execute(f"PRAGMA table_info({table})")]
                        rows = read_csv(folder / f"{name}.csv")
                        sql = f"INSERT INTO {table} VALUES ({','.join('?' for _ in cols)})"
                        db.executemany(sql, [[r[col] or None for col in cols] for r in rows])
                db.commit()
                self.file = file
                self.folder = folder
            finally:
                db.close()

    @contextmanager
    def connection(self, write=False):
        if self.demo:
            self._init_replay()
            db = sqlite3.connect(self.file)
            db.row_factory = sqlite3.Row
        else:
            db = postgres()
        try:
            if write and self.demo:
                db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def _query(self, db, sql, params=()):
        if self.demo:
            return db.execute(sql, tuple(v.isoformat() if isinstance(v, date) else v for v in params))
        return db.execute(sql.replace("?", "%s"), params)

    def dates(self):
        with self.connection() as db:
            return [r["order_date"] for r in db.execute(
                "SELECT DISTINCT order_date FROM t_order_recommendation ORDER BY order_date DESC")]

    def jobs(self):
        with self.connection() as db:
            return [dict(r) for r in db.execute("SELECT * FROM t_batch_job_log ORDER BY job_execution_id DESC LIMIT 1000")]

    def orders(self, day):
        with self.connection() as db:
            rows = self._query(db, """SELECT * FROM t_order_recommendation
                WHERE order_date=? ORDER BY store_id,product_id""", (day,))
            return [dict(row, version=version(dict(row))) for row in rows]

    def change(self, change: OrderChange):
        items = sorted(change.items, key=lambda i: (i.store_id, i.product_id))
        if len({(i.store_id, i.product_id) for i in items}) != len(items):
            raise HTTPException(422, "请勿重复提交同一商品")
        with self.connection(write=True) as db:
            for item in items:
                key = (change.order_date, item.store_id, item.product_id)
                where = " WHERE order_date=? AND store_id=? AND product_id=?"
                row = self._query(db, "SELECT * FROM t_order_recommendation" + where +
                                  ("" if self.demo else " FOR UPDATE"), key).fetchone()
                if not row or row["status"] != "DRAFT" or version(dict(row)) != item.version:
                    raise HTTPException(409, "发注单已变化或已批准，本次未写入。请刷新后重新核对")
                status = "APPROVED" if change.action == "approve" else "DRAFT"
                self._query(db, "UPDATE t_order_recommendation SET human_final_qty=?,status=?" + where,
                            (item.qty, status, *key))
        return {"changed": len(items), "status": status}
