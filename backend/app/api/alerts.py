from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Query
from sqlalchemy import select
from sqlalchemy.orm import Session as DBSession
from sqlalchemy.orm import joinedload, selectinload

from backend.app.database import Session
from backend.app.models.telemetry import Alert, AlertComment, ModelClock
from backend.app.schemas.telemetry import (
    AlertCloseIn,
    AlertCommentIn,
    AlertLevel,
    AlertOut,
    AlertStatus,
    ErrorOut,
    ModelTime,
)

router = APIRouter(prefix="/api/v1/alerts")
AlertId = Annotated[int, Path(ge=1, le=2_147_483_647)]
NotFound = {404: {"model": ErrorOut}}
StatusErrors = {**NotFound, 409: {"model": ErrorOut}}


@router.get("")
def list_alerts(
    status: AlertStatus | None = None,
    level: AlertLevel | None = None,
    camera_id: Annotated[int | None, Query(ge=1, le=2_147_483_647)] = None,
    since: Annotated[ModelTime | None, Query(alias="from")] = None,
    until: Annotated[ModelTime | None, Query(alias="to")] = None,
    limit: Annotated[int | None, Query(ge=1, le=100)] = None,
) -> list[AlertOut]:
    query = (
        select(Alert)
        .options(joinedload(Alert.comments))
        .order_by(
            Alert.started_at.desc(),
            Alert.id.desc(),
        )
    )
    for column, value in [
        (Alert.status, status),
        (Alert.level, level),
        (Alert.camera_id, camera_id),
    ]:
        if value is not None:
            query = query.where(column == value)
    if since is not None:
        query = query.where(Alert.started_at >= since)
    if until is not None:
        query = query.where(Alert.started_at <= until)
    if limit is not None:
        query = query.limit(limit)
    with Session() as session:
        return [
            AlertOut.model_validate(alert, from_attributes=True)
            for alert in session.scalars(query).unique()
        ]


@contextmanager
def edit_alert(alert_id: int) -> Iterator[tuple[DBSession, Alert, datetime]]:
    with Session.begin() as session:
        # Keep the same lock order as ingest, including when telemetry resolves this alert.
        clock = session.get_one(ModelClock, 1, with_for_update=True)
        alert = session.get(Alert, alert_id, options=(selectinload(Alert.comments),))
        if alert is None:
            raise HTTPException(404, "Оповещение не найдено")
        yield session, alert, clock.model_now or alert.started_at


def append_comment(alert: Alert, message: str, now: datetime) -> None:
    alert.comment = message
    alert.comments.append(AlertComment(text=message, created_at=now))


@router.post("/{alert_id}/ack", responses=StatusErrors)
def acknowledge_alert(alert_id: AlertId) -> AlertOut:
    with edit_alert(alert_id) as (_, alert, now):
        if alert.status == "closed":
            raise HTTPException(409, "Оповещение уже закрыто")
        if alert.status == "new":
            alert.status = "acked"
            alert.acked_at = now
        return AlertOut.model_validate(alert, from_attributes=True)


@router.post("/{alert_id}/close", responses=StatusErrors)
def close_alert(alert_id: AlertId, payload: AlertCloseIn | None = None) -> AlertOut:
    with edit_alert(alert_id) as (session, alert, now):
        if alert.status == "closed":
            raise HTTPException(409, "Оповещение уже закрыто")
        alert.status = "closed"
        alert.closed_at = now
        if payload and payload.comment is not None:
            append_comment(alert, payload.comment, now)
        session.flush()
        return AlertOut.model_validate(alert, from_attributes=True)


@router.post("/{alert_id}/comments", status_code=201, responses=NotFound)
def add_comment(alert_id: AlertId, payload: AlertCommentIn) -> AlertOut:
    with edit_alert(alert_id) as (session, alert, now):
        append_comment(alert, payload.text, now)
        session.flush()
        return AlertOut.model_validate(alert, from_attributes=True)
