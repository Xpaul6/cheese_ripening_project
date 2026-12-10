from typing import Annotated

from fastapi import APIRouter, HTTPException, Path
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from backend.app.api.camera_history import CameraPath, require_camera
from backend.app.database import Session
from backend.app.models.batches import Batch, BatchMovement
from backend.app.models.telemetry import Camera, ModelClock
from backend.app.schemas.batches import BatchCreate, BatchDetails, BatchShort, BatchStatus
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
def get_batch(batch_id: BatchId) -> BatchDetails:
    with Session.begin() as session:
        clock = session.get_one(ModelClock, 1, with_for_update={"read": True})
        batch = session.get(Batch, batch_id)
        if batch is None:
            raise HTTPException(404, "Партия не найдена")
        return details(session, batch, clock.model_now or batch.started_at)
