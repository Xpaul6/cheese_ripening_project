from typing import Annotated, Literal

from pydantic import BaseModel, Field, FiniteFloat, StringConstraints

from backend.app.schemas.predictions import PredictionOut
from backend.app.schemas.telemetry import (
    AlertOut,
    CameraId,
    ModelTime,
    ModelTimeOut,
    ReadingsSeriesOut,
)

BatchStatus = Literal["active", "ready", "shipped", "rejected"]
BatchLabel = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=120, pattern=r"^[^\x00]+$"),
]


class BatchCreate(BaseModel):
    number: BatchLabel
    cheese_type: BatchLabel
    started_at: ModelTime
    camera_id: CameraId
    initial_mass: Annotated[FiniteFloat, Field(strict=True, gt=0)]
    milk_fat: Annotated[FiniteFloat, Field(strict=True, ge=0, le=100)]
    milk_protein: Annotated[FiniteFloat, Field(strict=True, ge=0, le=100)]
    milk_acidity: Annotated[FiniteFloat, Field(strict=True, ge=0)]


class BatchShort(BaseModel):
    id: int
    number: str
    camera_id: int
    started_at: ModelTimeOut
    age_days: float
    status: BatchStatus


class BatchMovementOut(BaseModel):
    camera_id: int
    moved_at: ModelTimeOut


class BatchHistory(ReadingsSeriesOut):
    since: ModelTimeOut = Field(serialization_alias="from")
    to: ModelTimeOut
    step: int


class BatchDetails(BatchShort):
    cheese_type: str
    initial_mass: float
    milk_fat: float
    milk_protein: float
    milk_acidity: float
    aging_period: int
    time_out_of_regime_minutes: int
    movements: list[BatchMovementOut]
    history: list[BatchHistory]
    alerts: list[AlertOut]
    prediction: PredictionOut | None = None
    prediction_status: Literal["pending", "ready", "waiting_data", "error", "stale"] = "pending"
    prediction_message: str = "Ожидается автоматический расчёт прогноза."
    mass_loss_pct: float | None = None
