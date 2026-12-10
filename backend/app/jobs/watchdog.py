import asyncio
import logging
import os
from datetime import UTC, datetime, timedelta

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session as DBSession

from backend.app.database import Session
from backend.app.models.telemetry import ModelClock
from backend.app.repositories.telemetry import active_alerts, active_cameras
from backend.app.rules.telemetry import AlertRules

logger = logging.getLogger(__name__)


def advance_after_silence(
    session: DBSession,
    now: datetime,
    *,
    grace_seconds: float,
    seconds_per_model_hour: float,
) -> bool:
    clock = session.get_one(ModelClock, 1, with_for_update=True)
    if clock.last_batch_received_at is None or clock.last_batch_model_now is None:
        return False

    elapsed = (now - clock.last_batch_received_at).total_seconds()
    if elapsed < grace_seconds:
        return False

    anchor = clock.last_batch_model_now.astimezone(UTC)
    latest = clock.model_now or anchor
    projected_minutes = int(elapsed * 60 / seconds_per_model_hour)
    remaining_minutes = (datetime.max.replace(tzinfo=UTC) - anchor) // timedelta(minutes=1)
    through = anchor + timedelta(minutes=min(projected_minutes, remaining_minutes))
    if through <= latest or clock.started_at is None:
        return False

    rules = AlertRules(active_alerts(session), clock.started_at)
    for _, state in active_cameras(session):
        rules.advance(state, through)
    session.add_all(rules.created)
    clock.model_now = through
    return True


def tick(grace_seconds: float, seconds_per_model_hour: float) -> None:
    with Session.begin() as session:
        advance_after_silence(
            session,
            datetime.now(UTC),
            grace_seconds=grace_seconds,
            seconds_per_model_hour=seconds_per_model_hour,
        )


async def watch_telemetry() -> None:
    seconds_per_hour = float(os.getenv("EMULATOR_SECONDS_PER_MODEL_HOUR", "1.2"))
    minutes_per_batch = int(os.getenv("EMULATOR_BATCH_MINUTES", "96"))
    grace = max(5, 2 * minutes_per_batch * seconds_per_hour / 60)
    while True:
        await asyncio.sleep(0.5)
        try:
            await asyncio.to_thread(tick, grace, seconds_per_hour)
        except SQLAlchemyError:
            logger.exception("Could not update telemetry watchdog")
