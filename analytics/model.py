import json
import os
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from time import perf_counter

import lightgbm as lgb
import numpy as np

from .config import Settings
from .features import DataError, DAY, features, next_day, partitions

# Explicit allowlist. Never pass the target day's actuals or evaluation data to LightGBM.
COLUMNS = [
    "store_id", "product_id", "office", "residential", "shelf_life_days", "temp_sensitivity",
    "dow", "weekend", "holiday", "season_sin", "season_cos", "promo_plan",
    "lag_1", "lag_7", "lag_14", "avg_7", "avg_30", "std_7", "weekend_coef",
    "stockout_rate_7", "stockout_rate_30", "waste_avg_7", "closing_stock",
    "temp_avg_7", "rain_rate_7", "temp_last", "promo_last",
]
THREADS = min(os.cpu_count() or 1, 4)
TRAIN_LOCK = Lock()


class ModelError(RuntimeError):
    pass


def fit(x, y):
    ds = lgb.Dataset(x, label=y, feature_name=COLUMNS, categorical_feature=["store_id", "product_id", "dow"])
    return lgb.train({
        "objective": "poisson", "learning_rate": 0.08, "num_leaves": 48, "min_data_in_leaf": 40,
        "num_threads": THREADS, "seed": 42, "deterministic": True, "force_col_wise": True,
        "verbosity": -1,
    }, ds, num_boost_round=140)


def metrics(actual, predicted):
    errors = np.abs(actual - predicted)
    return {"mae": round(float(errors.mean()), 4),
            "rmse": round(float(np.sqrt((errors ** 2).mean())), 4),
            "wape": round(float(errors.sum() / actual.sum()), 6) if actual.sum() else None}


def train(settings: Settings, cutoff: date | None = None, validation_days: int = 28):
    if not TRAIN_LOCK.acquire(blocking=False):
        raise ModelError("Training is already running")
    try:
        cutoff = cutoff or max(partitions(settings), default=None)
        if cutoff is None:
            raise DataError("No Parquet partitions. Run Step 2 or set CVS_SALES_DIR")
        if validation_days < 1:
            raise DataError("validation_days must be positive")
        settings.artifacts.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=settings.artifacts) as temp:
            return _train(settings, cutoff, validation_days, Path(temp))
    finally:
        TRAIN_LOCK.release()


def _train(settings, cutoff, validation_days, temp):
    start = perf_counter()
    split = cutoff - (validation_days - 1) * DAY
    snapshot = temp / f"features-{cutoff}.parquet"
    with features(settings, cutoff, training=True) as db:
        # Simulated promotions are treated as scheduled in advance. No future observed weather.
        db.execute("""
            CREATE TEMP TABLE samples AS
            SELECT f.*, t.is_promo::INT AS promo_plan, t.sales_qty AS actual_sales
            FROM features f JOIN history t
              ON t.sales_date=f.target_date AND t.product_id=f.product_id AND t.store_id=f.store_id
            ORDER BY f.target_date, f.store_id, f.product_id
        """)
        first = db.execute("SELECT min(target_date) FROM samples").fetchone()[0]
        if first is None or (split - first).days < 14:
            raise DataError(f"Need at least {30 + 14 + validation_days} consecutive days "
                            "for lookback, training and validation")
        db.execute("COPY samples TO ? (FORMAT PARQUET, COMPRESSION ZSTD)", [str(snapshot)])
        values = db.execute("SELECT " + ",".join(COLUMNS) + """, actual_sales,
                            target_date >= ? AS holdout FROM samples
                            ORDER BY target_date, store_id, product_id""", [split]).fetchnumpy()
    x = np.column_stack([values[name] for name in COLUMNS]).astype(np.float32)
    y = values["actual_sales"].astype(np.float64)
    holdout = values["holdout"]
    if not np.isfinite(x).all() or not np.isfinite(y).all() or y.min() < 0:
        raise DataError("Training data contains invalid numbers")

    # Fixed training cutoff, rolling one-day-ahead evaluation on later dates.
    validation_model = fit(x[~holdout], y[~holdout])
    val = x[holdout]
    planned = validation_model.predict(val, num_threads=THREADS)
    val[:, COLUMNS.index("promo_plan")] = 0
    unplanned = validation_model.predict(val, num_threads=THREADS)
    scores = {
        "from": str(split), "through": str(cutoff), "rows": int(holdout.sum()),
        "fit_rows": int((~holdout).sum()),
        "mean_7": metrics(y[holdout], values["avg_7"][holdout]),
        "lightgbm_no_plan": metrics(y[holdout], unplanned),
        "lightgbm_known_promos": metrics(y[holdout], planned),
    }
    final = fit(x, y)
    meta = {
        "trained_through": str(cutoff), "first_label_date": str(first), "rows": len(y),
        "feature_count": len(COLUMNS), "validation": scores, "source": settings.source,
        "duration_seconds": round(perf_counter() - start, 3),
    }
    bundle = temp / f"model-{cutoff}.json"
    bundle.write_text(json.dumps({"meta": meta, "columns": COLUMNS, "booster": final.model_to_string()},
                                 allow_nan=False), encoding="utf-8")
    # Atomic replacement lets predictions continue using the previous complete model during training.
    snapshot.replace(settings.artifacts / snapshot.name)
    bundle.replace(settings.artifacts / bundle.name)
    return meta


def available_models(settings: Settings):
    return sorted(date.fromisoformat(p.stem[6:]) for p in settings.artifacts.glob("model-????-??-??.json"))


def load_model(settings: Settings, cutoff: date):
    eligible = [day for day in available_models(settings) if day <= cutoff]
    if not eligible:
        raise ModelError(f"Train a model with as_of_date on or before {cutoff} first")
    file = settings.artifacts / f"model-{eligible[-1]}.json"
    bundle = json.loads(file.read_text(encoding="utf-8"))
    if bundle["columns"] != COLUMNS or bundle["meta"]["trained_through"] != str(eligible[-1]):
        raise ModelError("Model schema or cutoff mismatch. Please retrain")
    return bundle


def predict(settings: Settings, cutoff: date, promos: list[int], store=None, product=None):
    bundle = load_model(settings, cutoff)
    rows = next_day(settings, cutoff, promos, store, product)
    x = np.array([[r[name] for name in COLUMNS] for r in rows], dtype=np.float32)
    model = lgb.Booster(model_str=bundle["booster"])
    forecasts = model.predict(x, num_threads=THREADS)
    if not np.isfinite(forecasts).all():
        raise ModelError("Invalid forecast")
    items = []
    for row, value in zip(rows, forecasts, strict=True):
        forecast = round(max(0.0, float(value)), 3)
        avg = row["avg_7"]
        delta = forecast - avg
        items.append({
            "store_id": row["store_id"], "product_id": row["product_id"],
            "product_name": row["product_name"], "store_type": row["store_type"],
            "shelf_life_days": row["shelf_life_days"], "closing_stock": row["closing_stock"],
            "avg_7": round(avg, 3), "avg_30": round(row["avg_30"], 3),
            "stockout_rate_7": round(row["stockout_rate_7"], 4),
            "is_promo": bool(row["promo_plan"]), "is_holiday": bool(row["holiday"]),
            "is_weekend": bool(row["weekend"]), "ai_predicted_sales": forecast,
            "change_ratio": round(delta / avg, 4) if avg else None,
            "anomaly": abs(delta) >= max(3, 0.3 * avg),
            "reason": None, "llm_reason_jp": None, "reason_source": "none",
        })
    return {"as_of_date": cutoff, "target_date": cutoff + DAY,
            "trained_through": bundle["meta"]["trained_through"], "items": items}
