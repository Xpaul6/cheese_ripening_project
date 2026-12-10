from datetime import datetime, timedelta
from typing import Annotated, Self

from fastapi import APIRouter, HTTPException, Path
from pydantic import BaseModel, Field, FiniteFloat, StringConstraints, model_validator
from sqlalchemy import select

from backend.app.database import Session
from backend.app.models.control import Command
from backend.app.models.telemetry import Alert, Camera, CameraRuleState, ModelClock, Regime
from backend.app.schemas.telemetry import ErrorOut, RegimeOut
from backend.app.services.command_delivery import dispatch_pending
from backend.app.services.telemetry import INITIAL_REGIME_DATE

router = APIRouter(prefix="/api/v1/settings")
CameraId = Annotated[int, Path(ge=1, le=2_147_483_647)]
NotFound = {404: {"model": ErrorOut}}


class RegimeInput(BaseModel):
    temp_min: Annotated[FiniteFloat, Field(ge=-10, le=40, strict=True)]
    temp_max: Annotated[FiniteFloat, Field(ge=-10, le=40, strict=True)]
    rh_min: Annotated[FiniteFloat, Field(ge=0, le=100, strict=True)]
    rh_max: Annotated[FiniteFloat, Field(ge=0, le=100, strict=True)]

    @model_validator(mode="after")
    def check_range(self) -> Self:
        if self.temp_min >= self.temp_max or self.rh_min >= self.rh_max:
            raise ValueError("Нижняя граница должна быть меньше верхней")
        return self


class CameraCreate(RegimeInput):
    name: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=1, max_length=80, pattern=r"^[^\x00]+$"
        ),
    ]
    period_no: Annotated[int, Field(ge=1, le=3, strict=True)]


class CameraActive(BaseModel):
    active: bool


class CameraSetting(BaseModel):
    id: int
    name: str
    period_no: int
    active: bool


@router.get("/cameras")
def list_camera_settings() -> list[CameraSetting]:
    with Session() as session:
        return [
            CameraSetting.model_validate(camera, from_attributes=True)
            for camera in session.scalars(select(Camera).order_by(Camera.id))
        ]


@router.get("/regimes")
def list_regimes() -> list[RegimeOut]:
    with Session() as session:
        query = (
            select(Regime)
            .distinct(Regime.camera_id)
            .order_by(
                Regime.camera_id,
                Regime.valid_from.desc(),
            )
        )
        return [
            RegimeOut.model_validate(regime, from_attributes=True)
            for regime in session.scalars(query)
        ]


def effective_at(now: datetime | None) -> datetime:
    if now is None:
        return INITIAL_REGIME_DATE
    try:
        # Keep the reading already stored at the current clock under its former limits.
        return now + timedelta(microseconds=1)
    except OverflowError as error:
        raise HTTPException(
            409, "Нельзя создать следующий режим за пределами модельного времени"
        ) from error


@router.post("/cameras", status_code=201)
def create_camera(payload: CameraCreate) -> CameraSetting:
    with Session.begin() as session:
        clock = session.get_one(ModelClock, 1, with_for_update=True)
        camera = Camera(name=payload.name, period_no=payload.period_no, active=True)
        session.add(camera)
        session.flush()
        session.add(CameraRuleState(camera_id=camera.id, monitoring_since=clock.model_now))
        session.add(
            Regime(
                camera_id=camera.id,
                valid_from=effective_at(clock.model_now),
                **payload.model_dump(exclude={"name", "period_no"}),
            )
        )
        return CameraSetting.model_validate(camera, from_attributes=True)


@router.put("/regimes/{camera_id}", responses=NotFound)
def update_regime(camera_id: CameraId, payload: RegimeInput) -> RegimeOut:
    with Session.begin() as session:
        clock = session.get_one(ModelClock, 1, with_for_update=True)
        if session.get(Camera, camera_id) is None:
            raise HTTPException(404, "Камера не найдена")
        valid_from = effective_at(clock.model_now)
        regime = session.get(Regime, (camera_id, valid_from))
        if regime is None:
            regime = Regime(camera_id=camera_id, valid_from=valid_from, **payload.model_dump())
            session.add(regime)
        else:
            for field, value in payload.model_dump().items():
                setattr(regime, field, value)
        state = session.get_one(CameraRuleState, camera_id)
        state.temperature_since = state.humidity_since = None
        return RegimeOut.model_validate(regime, from_attributes=True)


@router.put("/cameras/{camera_id}/active", responses=NotFound)
def set_camera_active(camera_id: CameraId, payload: CameraActive) -> CameraSetting:
    with Session.begin() as session:
        clock = session.get_one(ModelClock, 1, with_for_update=True)
        camera = session.get(Camera, camera_id)
        if camera is None:
            raise HTTPException(404, "Камера не найдена")
        if camera.active != payload.active:
            camera.active = payload.active
            state = session.get_one(CameraRuleState, camera_id)
            state.monitoring_since = clock.model_now
            state.last_valid_at = state.temperature = state.humidity = None
            state.temperature_since = state.humidity_since = None
            for alert in session.scalars(
                select(Alert).where(Alert.camera_id == camera_id, Alert.ended_at.is_(None))
            ):
                alert.ended_at = clock.model_now
            for command in session.scalars(
                select(Command).where(Command.camera_id == camera_id, Command.released_at.is_(None))
            ):
                command.released_at = clock.model_now
        result = CameraSetting.model_validate(camera, from_attributes=True)
    dispatch_pending(Session)
    return result
