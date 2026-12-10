from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Query
from sqlalchemy import select
from sqlalchemy.orm import Session as DBSession

from backend.app.database import Session
from backend.app.models.control import Command
from backend.app.models.telemetry import Camera
from backend.app.repositories.history import reading_series
from backend.app.schemas.telemetry import (
    CommandOut,
    ErrorOut,
    ModelTime,
    ReadingsSeriesOut,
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
        return reading_series(session, camera_id, since, until, step)


@router.get("/{camera_id}/commands", responses={404: {"model": ErrorOut}})
def camera_commands(
    camera_id: CameraPath,
    active: bool = False,
    actuator_state: bool = False,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
) -> list[CommandOut]:
    with Session() as session:
        require_camera(session, camera_id)
        query = select(Command).where(Command.camera_id == camera_id)
        if actuator_state:
            query = query.where(Command.issued_delivered.is_(True)).distinct(Command.type)
            query = query.order_by(Command.type, Command.issued_at.desc(), Command.id.desc())
        else:
            if active:
                query = query.where(Command.released_at.is_(None))
            query = query.order_by(Command.issued_at.desc(), Command.id.desc()).limit(limit)
        return [
            CommandOut.model_validate(command, from_attributes=True)
            for command in session.scalars(query)
        ]
