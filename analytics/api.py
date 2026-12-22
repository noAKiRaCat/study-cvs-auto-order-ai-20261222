from datetime import date
from typing import Annotated, Literal

import duckdb
from fastapi import FastAPI
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, PositiveInt

from .config import ROOT, Settings
from .dashboard import router
from .explain import explain
from .features import DataError, next_day, partitions
from .model import ModelError, available_models, load_model, predict, train


class RequestBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TrainRequest(RequestBody):
    as_of_date: date | None = None
    validation_days: Annotated[int, Field(ge=1, le=365)] = 28


class FeatureRequest(RequestBody):
    as_of_date: date
    store_id: PositiveInt | None = None
    product_id: PositiveInt | None = None
    promo_product_ids: list[PositiveInt] = Field(default_factory=list)


class PredictRequest(FeatureRequest):
    explain: bool = False
    language: Literal["ja", "zh"] = "ja"


class Forecast(BaseModel):
    store_id: int
    product_id: int
    product_name: str
    store_type: str
    shelf_life_days: int
    closing_stock: int
    avg_7: float
    avg_30: float
    stockout_rate_7: float
    is_promo: bool
    is_holiday: bool
    is_weekend: bool
    ai_predicted_sales: float
    change_ratio: float | None
    anomaly: bool
    reason: str | None
    llm_reason_jp: str | None
    reason_source: Literal["none", "template", "ollama"]


class ForecastBatch(BaseModel):
    as_of_date: date
    target_date: date
    trained_through: date
    items: list[Forecast]


def create_app(settings: Settings, operations=None) -> FastAPI:
    service = FastAPI(title="CVS Sales Forecast", version="0.1.0",
                      description="T is the last closed business day. Forecasts refer to T+1.")

    @service.exception_handler(DataError)
    def bad_data(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=422)

    @service.exception_handler(ModelError)
    def model_error(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @service.exception_handler(duckdb.Error)
    def parquet_error(request, exc):
        return JSONResponse({"detail": f"DuckDB: {exc}"}, status_code=503)

    @service.get("/health")
    def health():
        days = sorted(partitions(settings))
        models = available_models(settings)
        return {"status": "ok", "source": settings.source, "sales_dir": str(settings.sales),
                "partitions": len(days), "last_date": days[-1] if days else None,
                "models": models, "ollama_enabled": settings.ollama}

    @service.get("/model")
    def model_info(as_of_date: date | None = None):
        return load_model(settings, as_of_date or date.max)["meta"]

    @service.post("/features")
    def feature_rows(body: FeatureRequest):
        return next_day(settings, body.as_of_date, body.promo_product_ids, body.store_id, body.product_id)

    @service.post("/train")
    def train_model(body: TrainRequest):
        return train(settings, body.as_of_date, body.validation_days)

    @service.post("/predict", response_model=ForecastBatch)
    async def forecast(body: PredictRequest):
        result = await run_in_threadpool(predict, settings, body.as_of_date, body.promo_product_ids,
                                         body.store_id, body.product_id)
        if body.explain:
            await explain(result["items"], settings, body.language)
        return result

    service.include_router(router(settings, operations))
    ui = ROOT / "console/dist/browser"
    if (ui / "index.html").is_file():
        service.mount("/", StaticFiles(directory=ui, html=True), name="console")
    return service


app = create_app(Settings.load())
