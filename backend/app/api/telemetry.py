from collections import defaultdict
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import func, select

from backend.app.database import Session
from backend.app.models.telemetry import Alert, Camera, ModelClock, Reading
from backend.app.repositories.telemetry import (
    active_alerts,
    active_cameras,
    regimes_by_camera,
)
from backend.app.schemas.telemetry import (
    AlertLevel,
    AlertOut,
    AlertStatus,
    CameraOut,
    CameraStatus,
    ErrorOut,
    IngestRequest,
    IngestResponse,
    ModelClockOut,
    ModelTime,
    RegimeOut,
)
from backend.app.services.command_delivery import dispatch_pending
from backend.app.services.telemetry import INITIAL_REGIME_DATE, InvalidBatch, ingest

router = APIRouter(prefix="/api/v1")


@router.post(
    "/ingest",
    status_code=202,
    responses={400: {"model": ErrorOut, "description": "Невалидный батч"}},
)
def ingest_readings(batch: IngestRequest) -> IngestResponse:
    try:
        with Session.begin() as session:
            result = ingest(session, batch)
    except InvalidBatch as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    dispatch_pending(Session)
    return result


def camera_status(alerts: list[Alert], last_valid_at: datetime | None) -> CameraStatus:
    if last_valid_at is None or any(alert.parameter == "no_data" for alert in alerts):
        return "no_data"
    if any(alert.level == "critical" for alert in alerts):
        return "critical"
    return "warning" if alerts else "ok"


@router.get("/model-clock")
def get_model_clock() -> ModelClockOut:
    with Session() as session:
        # Each camera uses the leading (camera_id, ts) index to find its first row.
        first_reading_by_camera = (
            select(Reading.ts)
            .where(Reading.camera_id == Camera.id)
            .order_by(Reading.ts)
            .limit(1)
            .correlate(Camera)
            .scalar_subquery()
        )
        earliest = select(func.min(first_reading_by_camera)).select_from(Camera).scalar_subquery()
        model_now, history_started_at = session.execute(
            select(ModelClock.model_now, earliest).where(ModelClock.id == 1)
        ).one()
        return ModelClockOut(model_now=model_now, history_started_at=history_started_at)


@router.get("/cameras", response_model_exclude_unset=True)
def list_cameras() -> list[CameraOut]:
    with Session.begin() as session:
        clock = session.get_one(ModelClock, 1, with_for_update={"read": True})
        regimes = regimes_by_camera(session, clock.model_now or INITIAL_REGIME_DATE)
        alerts_by_camera = defaultdict(list)
        for alert in active_alerts(session):
            alerts_by_camera[alert.camera_id].append(alert)

        cameras = []
        for camera, state in active_cameras(session):
            alerts = alerts_by_camera[camera.id]
            status = camera_status(alerts, state.last_valid_at)
            result = CameraOut(
                id=camera.id,
                name=camera.name,
                status=status,
                temperature=None if status == "no_data" else state.temperature,
                humidity=None if status == "no_data" else state.humidity,
                last_reading_at=state.last_valid_at,
                batches_count=0,
                active_alerts_count=len(alerts),
            )
            if regimes[camera.id]:
                result.regime = RegimeOut.model_validate(
                    regimes[camera.id][0], from_attributes=True
                )
            cameras.append(result)
        return sorted(cameras, key=lambda camera: (camera.status == "ok", camera.id))


@router.get("/alerts")
def list_alerts(
    status: AlertStatus | None = None,
    level: AlertLevel | None = None,
    camera_id: Annotated[int | None, Query(ge=1, le=2_147_483_647)] = None,
    since: Annotated[ModelTime | None, Query(alias="from")] = None,
    until: Annotated[ModelTime | None, Query(alias="to")] = None,
) -> list[AlertOut]:
    query = select(Alert).order_by(Alert.started_at.desc(), Alert.id.desc())
    for column, value in [
        (Alert.status, status),
        (Alert.level, level),
        (Alert.camera_id, camera_id),
    ]:
        if value is not None:
            query = query.where(column == value)
    if since is not None:
        query = query.where(Alert.started_at >= since.astimezone(UTC))
    if until is not None:
        query = query.where(Alert.started_at <= until.astimezone(UTC))
    with Session() as session:
        return [
            AlertOut.model_validate(alert, from_attributes=True) for alert in session.scalars(query)
        ]
