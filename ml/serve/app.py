"""Run from repo root: python -m uvicorn ml.serve.app:app --port 8001."""

import logging
import os
from contextlib import asynccontextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Annotated, Literal

import pandas as pd
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import SQLAlchemyError

from ml.features import DAILY_COLUMNS
from ml.serve.model import PredictionModel
from ml.serve.repository import (
    CsvOutcomesRepository,
    CsvRepository,
    IncompleteHistoryError,
    SqlRepository,
)

logger = logging.getLogger(__name__)


class PredictRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    batch_ids: list[Annotated[int, Field(strict=True, gt=0)]] = Field(min_length=1, max_length=1000)


class Factor(BaseModel):
    feature: str
    label: str
    impact: float
    value: float | None = None
    unit: str | None = None
    direction: Literal["increases_risk", "decreases_risk"] | None = None


class Prediction(BaseModel):
    batch_id: int
    computed_at: datetime
    ready_date: date
    days_left: int = Field(ge=0)
    risk_level: Literal["low", "medium", "high"]
    probabilities: dict[str, float]
    top_factors: list[Factor]
    validity: Literal["in_domain", "out_of_domain", "unknown"] = "unknown"
    validity_reasons: list[str] = Field(default_factory=list)
    ready_date_interval: dict | None = None


class PredictResponse(BaseModel):
    predictions: list[Prediction]
    model_version: str


class DemoPrediction(Prediction):
    actual_ready_date: date | None = None
    error_days: int | None = None
    absolute_error_days: int | None = None
    comparison_status: Literal["available", "not_configured", "missing_outcome", "unavailable"]


class DemoPredictResponse(BaseModel):
    predictions: list[DemoPrediction]


class DemoBatch(BaseModel):
    batch_id: int
    started_at: date
    features_date: date
    age_days: int
    period_no: int


class DemoBatchesResponse(BaseModel):
    model_now: datetime
    batches: list[DemoBatch]


def create_app(
    model_dir: Path | None = None, repository=None, outcomes_path: Path | None = None
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        load_dotenv()
        app.state.model = None
        app.state.repository = repository
        outcome_file = outcomes_path or (
            Path(os.environ["ML_OUTCOMES_CSV"]) if os.getenv("ML_OUTCOMES_CSV") else None
        )
        app.state.outcomes = CsvOutcomesRepository(outcome_file) if outcome_file else None
        directory = model_dir or (
            Path(os.environ["ML_MODEL_DIR"]) if os.getenv("ML_MODEL_DIR") else None
        )
        try:
            if directory is not None:
                app.state.model = PredictionModel(directory)
            if repository is None:
                if os.getenv("ML_FEATURES_CSV"):
                    app.state.repository = CsvRepository(
                        Path(os.environ["ML_FEATURES_CSV"]), os.getenv("ML_MODEL_NOW")
                    )
                elif os.getenv("ML_DATABASE_URL"):
                    app.state.repository = SqlRepository(os.environ["ML_DATABASE_URL"])
        except Exception:
            logger.exception("ML initialization failed")
        yield
        if repository is None and hasattr(app.state.repository, "close"):
            app.state.repository.close()

    app = FastAPI(title="Cheese ripening ML", version="0.1.0", lifespan=lifespan)
    static_dir = Path(__file__).parent / "static"
    app.mount("/static", StaticFiles(directory=static_dir), name="static")

    @app.get("/", include_in_schema=False)
    def demo_page():
        return FileResponse(static_dir / "index.html", headers={"Cache-Control": "no-cache"})

    @app.get("/demo/batches", response_model=DemoBatchesResponse)
    def demo_batches():
        repository = app.state.repository
        if repository is None:
            raise HTTPException(503, "Источник признаков не настроен")
        if not isinstance(repository, CsvRepository):
            raise HTTPException(503, "Для демонстрационной страницы задайте ML_FEATURES_CSV")
        try:
            data, now = repository.list_batches()
        except (OSError, ValueError, KeyError):
            logger.exception("Demo batch list unavailable")
            raise HTTPException(503, "Не удалось прочитать список партий из CSV") from None
        return {
            "model_now": now,
            "batches": [
                {
                    "batch_id": int(row.batch_id),
                    "started_at": row.started_at.date(),
                    "features_date": row.date.date(),
                    "age_days": int(row.age_days),
                    "period_no": int(row.period_no),
                }
                for row in data.itertuples(index=False)
            ],
        }

    def require_model():
        if app.state.model is None:
            raise HTTPException(503, "Модель не загружена. Обучите её и задайте ML_MODEL_DIR")
        return app.state.model

    @app.get("/health")
    def health():
        require_model()
        if app.state.repository is None:
            raise HTTPException(503, "Источник признаков не настроен")
        try:
            data, now = app.state.repository.load([])
            if set(DAILY_COLUMNS) - set(data.columns) or now.tzinfo is None:
                raise ValueError("Invalid source schema or model clock")
        except (OSError, ValueError, KeyError, SQLAlchemyError):
            logger.exception("ML readiness probe failed")
            raise HTTPException(
                503, "Источник признаков недоступен или имеет неверный формат"
            ) from None
        return {"status": "ok", "model_version": app.state.model.info["version"]}

    @app.get("/model/info")
    def model_info():
        return require_model().info

    @app.post("/predict", response_model=PredictResponse, response_model_exclude_none=True)
    def predict(request: PredictRequest):
        model = require_model()
        if app.state.repository is None:
            raise HTTPException(503, "Задайте ML_FEATURES_CSV или ML_DATABASE_URL")
        if len(set(request.batch_ids)) != len(request.batch_ids):
            raise HTTPException(422, "batch_ids содержит дубли")
        try:
            daily, now = app.state.repository.load(request.batch_ids)
        except IncompleteHistoryError as exc:
            raise HTTPException(409, str(exc)) from None
        except (OSError, ValueError, KeyError, SQLAlchemyError):
            logger.exception("Feature source unavailable")
            raise HTTPException(
                503, "Источник признаков недоступен или имеет неверный формат"
            ) from None
        if "batch_id" not in daily.columns:
            raise HTTPException(503, "Источник признаков не содержит batch_id")
        missing = sorted(set(request.batch_ids) - set(daily.batch_id))
        if missing:
            raise HTTPException(404, {"missing_batch_ids": missing})
        try:
            return {
                "predictions": model.predict(daily, now, request.batch_ids),
                "model_version": model.info["version"],
            }
        except KeyError:
            raise HTTPException(404, "Нет истории партий на модельную дату") from None
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None

    @app.post(
        "/demo/predict", response_model=DemoPredictResponse, response_model_exclude_unset=True
    )
    def demo_predict(request: PredictRequest):
        # Finish inference before reading any outcome data. /predict remains label-free.
        predictions = predict(request)["predictions"]
        outcomes = {}
        status = "not_configured"
        starts = {}
        if app.state.outcomes is not None:
            try:
                outcomes = app.state.outcomes.load(request.batch_ids)
                daily, _ = app.state.repository.load(request.batch_ids)
                starts = (
                    pd.to_datetime(daily.started_at, utc=True)
                    .dt.date.groupby(daily.batch_id)
                    .first()
                    .to_dict()
                )
                status = "available"
            except (OSError, ValueError, KeyError, OverflowError, SQLAlchemyError):
                logger.exception("Synthetic outcomes unavailable")
                status = "unavailable"
        result = []
        for prediction in predictions:
            outcome = outcomes.get(prediction["batch_id"])
            item = {
                **prediction,
                "comparison_status": status,
                "actual_ready_date": None,
                "error_days": None,
                "absolute_error_days": None,
            }
            if status == "available":
                if outcome is None:
                    item["comparison_status"] = "missing_outcome"
                elif outcome["started_at"] != starts.get(prediction["batch_id"]):
                    item["comparison_status"] = "unavailable"
                else:
                    actual = outcome["actual_ready_date"]
                    error = (date.fromisoformat(prediction["ready_date"]) - actual).days
                    item.update(
                        actual_ready_date=actual, error_days=error, absolute_error_days=abs(error)
                    )
            result.append(item)
        return {"predictions": result}

    return app


app = create_app()
