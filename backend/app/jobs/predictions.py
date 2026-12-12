"""Refresh forecasts once per model date, with durable state and short I/O retries."""

import asyncio
import logging
import os
from datetime import UTC, datetime, timedelta

import httpx
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from pydantic import ValidationError
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session as DBSession

from backend.app.database import Session
from backend.app.models.batches import Batch
from backend.app.models.predictions import Prediction, PredictionState
from backend.app.models.telemetry import ModelClock
from backend.app.schemas.predictions import PredictionOut
from backend.app.services.daily_features import aggregate_daily_features

logger = logging.getLogger(__name__)
LOCK_KEY = 73102006


def request_prediction(batch_id: int) -> tuple[dict, str]:
    with httpx.Client(
        base_url=os.getenv("ML_URL", "http://127.0.0.1:8001"),
        timeout=float(os.getenv("ML_TIMEOUT_SECONDS", "5")),
        trust_env=False,
    ) as client:
        response = client.post("/predict", json={"batch_ids": [batch_id]})
        response.raise_for_status()
        body = response.json()
        predictions = body["predictions"]
        if len(predictions) != 1 or predictions[0]["batch_id"] != batch_id:
            raise ValueError("ML вернул другую партию или неверное число прогнозов")
        return predictions[0], body["model_version"]


def refresh_due_batches(
    session_factory=Session,
    batch_ids: list[int] | None = None,
    *,
    force: bool = False,
    predictor=None,
    wall_now: datetime | None = None,
):
    predictor = predictor or request_prediction
    wall_now = wall_now or datetime.now(UTC)
    coverage = float(os.getenv("ML_MIN_COVERAGE", "0.95"))
    retry = float(os.getenv("ML_RETRY_SECONDS", "5"))
    if not 0 < coverage <= 1:
        raise ValueError("ML_MIN_COVERAGE должен быть в диапазоне (0, 1]")
    engine = session_factory.kw["bind"]
    # Keep one dedicated connection so the session-level lock cannot leak into the pool.
    with engine.connect() as connection:
        locked = connection.scalar(
            text("SELECT pg_try_advisory_lock(hashtext(current_schema()), :key)"), {"key": LOCK_KEY}
        )
        connection.commit()
        if not locked:
            return
        try:
            with DBSession(bind=connection) as session:
                now = session.get_one(ModelClock, 1).model_now
                if now is None:
                    return
                today = now.astimezone(UTC).date()
                query = select(Batch.id).where(Batch.status == "active")
                if batch_ids is not None:
                    query = query.where(Batch.id.in_(batch_ids))
                ids = list(session.scalars(query.order_by(Batch.id.desc())))
                session.commit()
                for batch_id in ids:
                    # Aggregating a long-lived batch can cross a model midnight.
                    # Each following batch must use the current committed clock.
                    now = session.get_one(ModelClock, 1, populate_existing=True).model_now
                    today = now.astimezone(UTC).date()
                    batch = session.get(Batch, batch_id)
                    state = session.get(PredictionState, batch_id)
                    if state and state.feature_date == today and not force:
                        if state.status == "ready":
                            session.commit()
                            continue
                        if state.attempted_at and wall_now - state.attempted_at < timedelta(
                            seconds=retry
                        ):
                            session.commit()
                            continue
                    if state is None:
                        state = PredictionState(batch_id=batch_id, status="pending", message="")
                        session.add(state)
                    state.feature_date, state.attempted_at = today, wall_now
                    complete, message = aggregate_daily_features(session, batch, now, coverage)
                    state.status = "pending" if complete else "waiting_data"
                    state.message = "Выполняется расчёт прогноза." if complete else message
                    session.commit()  # ML reads the committed feature snapshot using another connection.
                    if not complete:
                        continue
                    try:
                        raw, version = predictor(batch_id)
                        result = PredictionOut.model_validate({**raw, "model_version": version})
                        live_now = session.get_one(ModelClock, 1, populate_existing=True).model_now
                        if (
                            result.batch_id != batch_id
                            or not version
                            or result.computed_at.astimezone(UTC).date() != today
                            or result.computed_at > live_now
                            or result.ready_date < today
                            or result.days_left != (result.ready_date - today).days
                        ):
                            raise ValueError("ML вернул прогноз для другого модельного времени")
                        values = result.model_dump(exclude={"days_left"}, mode="python")
                        values["ready_date_interval"] = (
                            result.ready_date_interval.model_dump(mode="json")
                            if result.ready_date_interval
                            else None
                        )
                        values["top_factors"] = [
                            factor.model_dump(exclude_none=True) for factor in result.top_factors
                        ]
                        statement = (
                            insert(Prediction)
                            .values(**values)
                            .on_conflict_do_update(
                                index_elements=[Prediction.batch_id, Prediction.computed_at],
                                set_={
                                    key: value
                                    for key, value in values.items()
                                    if key not in ("batch_id", "computed_at")
                                },
                            )
                        )
                        session.execute(statement)
                        state.status, state.message = "ready", "Прогноз актуален."
                        session.commit()
                    except (httpx.HTTPError, ValidationError, ValueError, KeyError, TypeError):
                        session.rollback()
                        state = session.get_one(PredictionState, batch_id)
                        state.status = "error"
                        state.message = "ML-сервис недоступен или вернул некорректный ответ. Повторим расчёт автоматически."
                        session.commit()
                        logger.warning("ML prediction failed for batch %s", batch_id, exc_info=True)
        finally:
            connection.rollback()
            connection.execute(
                text("SELECT pg_advisory_unlock(hashtext(current_schema()), :key)"),
                {"key": LOCK_KEY},
            )
            connection.commit()


async def watch_predictions():
    def tick():
        try:
            refresh_due_batches()
        except (SQLAlchemyError, ValueError):
            logger.exception("ML scheduler tick failed")

    scheduler = AsyncIOScheduler()
    scheduler.add_job(
        tick,
        "interval",
        seconds=float(os.getenv("ML_POLL_SECONDS", "1")),
        max_instances=1,
        coalesce=True,
    )
    scheduler.start()
    try:
        await asyncio.Event().wait()
    finally:
        scheduler.shutdown(wait=False)
