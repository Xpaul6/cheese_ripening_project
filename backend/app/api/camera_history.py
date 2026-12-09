from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Query
from sqlalchemy import bindparam, func, select
from sqlalchemy.orm import Session as DBSession

from backend.app.database import Session
from backend.app.models.control import Command
from backend.app.models.telemetry import TIMESTAMP, Camera, Reading, Regime
from backend.app.schemas.telemetry import (
    CommandOut,
    ErrorOut,
    ModelTime,
    ReadingPointOut,
    ReadingsSeriesOut,
    RegimeOut,
)

router = APIRouter(prefix="/api/v1/cameras")
CameraPath = Annotated[int, Path(ge=1, le=2_147_483_647)]


def require_camera(session: DBSession, camera_id: int) -> None:
    if session.get(Camera, camera_id) is None:
        raise HTTPException(404, "Камера не найдена")


@router.get(
    "/{camera_id}/readings",
    responses={400: {"model": ErrorOut}, 404: {"model": ErrorOut}},
)
def camera_readings(
    camera_id: CameraPath,
    since: Annotated[ModelTime, Query(alias="from")],
    until: Annotated[ModelTime, Query(alias="to")],
    step: Annotated[int, Query(ge=1, le=1440)] = 10,
) -> ReadingsSeriesOut:
    if since > until:
        raise HTTPException(400, "Начало периода позже его окончания")

    with Session() as session:
        require_camera(session, camera_id)
        bucket = func.date_bin(
            timedelta(minutes=step),
            Reading.ts,
            bindparam("origin", since, type_=TIMESTAMP),
        )
        samples = (
            select(Reading)
            .where(Reading.camera_id == camera_id, Reading.ts.between(since, until))
            .distinct(bucket, Reading.is_anomaly)
            .order_by(bucket, Reading.is_anomaly, Reading.ts.desc())
        )
        points = sorted(session.scalars(samples), key=lambda point: point.ts)
        first_regime = session.scalar(
            select(Regime)
            .where(Regime.camera_id == camera_id, Regime.valid_from <= since)
            .order_by(Regime.valid_from.desc())
            .limit(1)
        )
        later_regimes = session.scalars(
            select(Regime)
            .where(
                Regime.camera_id == camera_id, Regime.valid_from > since, Regime.valid_from <= until
            )
            .order_by(Regime.valid_from)
        )
        regimes = [first_regime] if first_regime is not None else []
        regimes.extend(later_regimes)
        return ReadingsSeriesOut(
            camera_id=camera_id,
            points=[
                ReadingPointOut.model_validate(point, from_attributes=True) for point in points
            ],
            regimes=[RegimeOut.model_validate(regime, from_attributes=True) for regime in regimes],
        )


@router.get("/{camera_id}/commands", responses={404: {"model": ErrorOut}})
def camera_commands(
    camera_id: CameraPath,
    active: bool = False,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
) -> list[CommandOut]:
    with Session() as session:
        require_camera(session, camera_id)
        query = select(Command).where(Command.camera_id == camera_id)
        if active:
            query = query.where(Command.released_at.is_(None))
        return [
            CommandOut.model_validate(command, from_attributes=True)
            for command in session.scalars(
                query.order_by(Command.issued_at.desc(), Command.id.desc()).limit(limit)
            )
        ]
