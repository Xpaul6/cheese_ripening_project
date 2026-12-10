from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    Field,
    FiniteFloat,
    StringConstraints,
)


def parse_model_time(value: object) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        parsed = datetime.fromisoformat(value)
    else:
        raise ValueError("Ожидается строка с датой и временем ISO 8601")
    if isinstance(value, str) and "T" not in value:
        raise ValueError("Дата и время должны быть разделены символом T")
    try:
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=UTC)
        return parsed.astimezone(UTC)
    except OverflowError as error:
        raise ValueError("Дата и время выходят за допустимые пределы") from error


def utc_time(value: datetime) -> datetime:
    return value.astimezone(UTC)


ModelTime = Annotated[datetime, BeforeValidator(parse_model_time)]
ModelTimeOut = Annotated[datetime, AfterValidator(utc_time)]
CameraId = Annotated[int, Field(gt=0, le=2_147_483_647, strict=True)]
CommandType = Literal["cool", "heat", "humidify", "dehumidify"]
AlertLevel = Literal["warning", "critical"]
AlertStatus = Literal["new", "acked", "closed"]
CameraStatus = Literal["ok", "warning", "critical", "no_data"]


class ErrorOut(BaseModel):
    detail: str


class ReadingIn(BaseModel):
    camera_id: CameraId
    ts: ModelTime
    temperature: Annotated[FiniteFloat, Field(strict=True)]
    humidity: Annotated[FiniteFloat, Field(strict=True)]


class IngestRequest(BaseModel):
    model_now: ModelTime
    readings: Annotated[list[ReadingIn], Field(min_length=1, max_length=2000)]


class ModelClockOut(BaseModel):
    model_now: ModelTimeOut | None
    history_started_at: ModelTimeOut | None


class IngestResponse(BaseModel):
    accepted: int
    anomalies: int
    duplicates: int
    alerts_created: int
    commands_issued: int
    model_now: ModelTimeOut


class RegimeOut(BaseModel):
    camera_id: int
    temp_min: float
    temp_max: float
    rh_min: float
    rh_max: float
    valid_from: ModelTimeOut


class CameraOut(BaseModel):
    id: int
    name: str
    status: CameraStatus
    temperature: float | None
    humidity: float | None
    last_reading_at: ModelTimeOut | None
    batches_count: int
    active_alerts_count: int
    regime: RegimeOut | None = None


CommentText = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=1000, pattern=r"^[^\x00]+$"),
]


class AlertCommentIn(BaseModel):
    text: CommentText


class AlertCloseIn(BaseModel):
    comment: CommentText | None = None


class AlertCommentOut(BaseModel):
    id: int
    text: str
    created_at: ModelTimeOut | None


class AlertOut(BaseModel):
    id: int
    camera_id: int
    parameter: Literal["temperature", "humidity", "no_data"]
    level: AlertLevel
    started_at: ModelTimeOut
    ended_at: ModelTimeOut | None
    status: AlertStatus
    value: float | None
    violated_bound: Literal["temp_min", "temp_max", "rh_min", "rh_max"] | None
    comment: str | None
    acked_at: ModelTimeOut | None
    closed_at: ModelTimeOut | None
    comments: list[AlertCommentOut]


class ReadingPointOut(BaseModel):
    ts: ModelTimeOut
    temperature: float
    humidity: float
    is_anomaly: bool


class ReadingsSeriesOut(BaseModel):
    camera_id: int
    points: list[ReadingPointOut]
    regimes: list[RegimeOut]


class CommandEvent(BaseModel):
    command_id: int
    type: CommandType
    enabled: bool
    ts: ModelTimeOut


class CommandOut(BaseModel):
    id: int
    camera_id: int
    type: CommandType
    issued_at: ModelTimeOut
    released_at: ModelTimeOut | None
    issued_delivered: bool
    released_delivered: bool
