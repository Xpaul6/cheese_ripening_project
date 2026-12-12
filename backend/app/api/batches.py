import os
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, HTTPException, Path
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from backend.app.api.camera_history import CameraPath, require_camera
from backend.app.database import Session
from backend.app.jobs.predictions import refresh_due_batches
from backend.app.models.batches import Batch, BatchMovement
from backend.app.models.predictions import MassCheck
from backend.app.models.telemetry import Camera, ModelClock
from backend.app.schemas.batches import BatchCreate, BatchDetails, BatchShort, BatchStatus
from backend.app.schemas.predictions import MassCheckIn
from backend.app.schemas.telemetry import ErrorOut
from backend.app.services.batches import details, summary

router = APIRouter(prefix="/api/v1")
BatchId = Annotated[int, Path(ge=1, le=2_147_483_647)]


@router.get("/cameras/{camera_id}/batches", responses={404: {"model": ErrorOut}})
def camera_batches(camera_id: CameraPath, status: BatchStatus | None = None) -> list[BatchShort]:
    with Session.begin() as session:
        clock = session.get_one(ModelClock, 1, with_for_update={"read": True})
        require_camera(session, camera_id)
        query = select(Batch).where(Batch.current_camera_id == camera_id)
        if status is not None:
            query = query.where(Batch.status == status)
        return [
            summary(batch, clock.model_now or batch.started_at)
            for batch in session.scalars(query.order_by(Batch.started_at.desc(), Batch.id.desc()))
        ]


@router.post(
    "/batches", status_code=201, responses={400: {"model": ErrorOut}, 409: {"model": ErrorOut}}
)
def create_batch(payload: BatchCreate) -> BatchDetails:
    with Session.begin() as session:
        clock = session.get_one(ModelClock, 1, with_for_update=True)
        camera = session.get(Camera, payload.camera_id)
        if camera is None or not camera.active:
            raise HTTPException(400, "Камера не найдена или отключена")
        now = clock.model_now or payload.started_at
        if payload.started_at > now:
            raise HTTPException(400, "Дата закладки позже модельного времени")
        batch = session.scalar(
            insert(Batch)
            .values(
                **payload.model_dump(exclude={"camera_id"}),
                current_camera_id=camera.id,
            )
            .on_conflict_do_nothing(index_elements=[Batch.number])
            .returning(Batch)
        )
        if batch is None:
            raise HTTPException(409, "Партия с таким номером уже зарегистрирована")
        session.add(
            BatchMovement(batch_id=batch.id, camera_id=camera.id, moved_at=batch.started_at)
        )
        session.flush()
        return details(session, batch, now)


@router.get("/batches/{batch_id}", responses={404: {"model": ErrorOut}})
def get_batch(batch_id: BatchId, background_tasks: BackgroundTasks) -> BatchDetails:
    with Session.begin() as session:
        # A consistent read snapshot must not lock the clock while history is rendered.
        session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        clock = session.get_one(ModelClock, 1)
        batch = session.get(Batch, batch_id)
        if batch is None:
            raise HTTPException(404, "Партия не найдена")
        if os.getenv("ML_SCHEDULER", "1") == "1":
            background_tasks.add_task(refresh_due_batches, Session, [batch_id])
        return details(session, batch, clock.model_now or batch.started_at)


@router.post("/batches/{batch_id}/mass-checks", status_code=201)
def add_mass_check(batch_id: BatchId, payload: MassCheckIn) -> BatchDetails:
    with Session.begin() as session:
        batch = session.get(Batch, batch_id)
        if batch is None:
            raise HTTPException(404, "Партия не найдена")
        now = session.get_one(ModelClock, 1).model_now
        measured_at = payload.measured_at or now
        if (
            now is None
            or measured_at < batch.started_at
            or measured_at > now
            or payload.mass > batch.initial_mass
        ):
            raise HTTPException(400, "Проверьте модельную дату и массу замера")
        statement = insert(MassCheck).values(
            batch_id=batch_id, measured_at=measured_at, mass=payload.mass
        )
        session.execute(
            statement.on_conflict_do_update(
                index_elements=[MassCheck.batch_id, MassCheck.measured_at],
                set_={"mass": payload.mass},
            )
        )
        session.flush()
        return details(session, batch, now)
