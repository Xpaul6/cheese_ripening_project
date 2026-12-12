from dataclasses import dataclass
from datetime import UTC, datetime
from math import ceil

from sqlalchemy import and_, func, or_, select, true
from sqlalchemy.orm import Session, joinedload

from backend.app.models.batches import Batch, BatchMovement
from backend.app.models.predictions import MassCheck, Prediction, PredictionState
from backend.app.models.telemetry import Alert, Reading, Regime
from backend.app.repositories.history import reading_series
from backend.app.schemas.batches import BatchDetails, BatchHistory, BatchMovementOut, BatchShort
from backend.app.schemas.predictions import PredictionOut
from backend.app.schemas.telemetry import AlertOut


@dataclass(frozen=True)
class Stay:
    camera_id: int
    since: datetime
    until: datetime
    end_exclusive: bool

    def includes_reading(self):
        end = Reading.ts < self.until if self.end_exclusive else Reading.ts <= self.until
        return and_(Reading.camera_id == self.camera_id, Reading.ts >= self.since, end)

    def intersects_alert(self):
        start = (
            Alert.started_at < self.until if self.end_exclusive else Alert.started_at <= self.until
        )
        return and_(
            Alert.camera_id == self.camera_id,
            start,
            or_(Alert.ended_at.is_(None), Alert.ended_at > self.since),
        )


def summary(batch: Batch, now: datetime) -> BatchShort:
    days = max(0, (now - batch.started_at).total_seconds() / 86400)
    return BatchShort(
        id=batch.id,
        number=batch.number,
        camera_id=batch.current_camera_id,
        started_at=batch.started_at,
        age_days=round(days, 4),
        status=batch.status,
    )


def time_out_of_regime(session: Session, stays: list[Stay]) -> int:
    applicable_regime = (
        select(Regime.temp_min, Regime.temp_max, Regime.rh_min, Regime.rh_max)
        .where(Regime.camera_id == Reading.camera_id, Regime.valid_from <= Reading.ts)
        .order_by(Regime.valid_from.desc())
        .limit(1)
        .lateral()
    )
    minute = func.date_trunc("minute", Reading.ts)
    query = (
        select(func.count(minute.distinct()))
        .select_from(Reading)
        .join(applicable_regime, true())
        .where(
            or_(*(stay.includes_reading() for stay in stays)),
            Reading.is_anomaly.is_(False),
            or_(
                ~Reading.temperature.between(
                    applicable_regime.c.temp_min, applicable_regime.c.temp_max
                ),
                ~Reading.humidity.between(applicable_regime.c.rh_min, applicable_regime.c.rh_max),
            ),
        )
    )
    return session.scalar(query) or 0


def batch_history(session: Session, stay: Stay) -> BatchHistory:
    first = session.scalar(select(func.min(Reading.ts)).where(stay.includes_reading()))
    since = first or stay.since
    step = min(1440, max(1, ceil((stay.until - since).total_seconds() / 60 / 300)))
    series = reading_series(
        session,
        stay.camera_id,
        since,
        stay.until,
        step,
        end_exclusive=stay.end_exclusive,
    )
    return BatchHistory(**series.model_dump(), since=since, to=stay.until, step=step)


def details(session: Session, batch: Batch, now: datetime) -> BatchDetails:
    short = summary(batch, now)
    movements = list(
        session.scalars(
            select(BatchMovement)
            .where(BatchMovement.batch_id == batch.id, BatchMovement.moved_at <= now)
            .order_by(BatchMovement.moved_at)
        )
    )
    stays = [
        Stay(
            movement.camera_id,
            movement.moved_at,
            movements[index + 1].moved_at if index + 1 < len(movements) else now,
            index + 1 < len(movements),
        )
        for index, movement in enumerate(movements)
    ]
    alerts = (
        list(
            session.scalars(
                select(Alert)
                .options(joinedload(Alert.comments))
                .where(or_(*(stay.intersects_alert() for stay in stays)))
                .order_by(Alert.started_at.desc(), Alert.id.desc())
            ).unique()
        )
        if stays
        else []
    )
    elapsed_days = (now - batch.started_at).days
    mass = session.scalar(
        select(MassCheck.mass)
        .where(MassCheck.batch_id == batch.id, MassCheck.measured_at <= now)
        .order_by(MassCheck.measured_at.desc())
        .limit(1)
    )
    latest = session.scalar(
        select(Prediction)
        .where(Prediction.batch_id == batch.id)
        .order_by(Prediction.computed_at.desc())
        .limit(1)
    )
    state = session.get(PredictionState, batch.id)
    prediction = None
    status = state.status if state else "pending"
    message = state.message if state else "Ожидается автоматический расчёт прогноза."
    if latest is not None:
        prediction = PredictionOut(
            batch_id=batch.id,
            computed_at=latest.computed_at,
            ready_date=latest.ready_date,
            days_left=max(0, (latest.ready_date - now.astimezone(UTC).date()).days),
            risk_level=latest.risk_level,
            probabilities=latest.probabilities,
            top_factors=latest.top_factors,
            model_version=latest.model_version,
            validity=latest.validity,
            validity_reasons=latest.validity_reasons,
            ready_date_interval=latest.ready_date_interval,
        )
        if (
            status == "ready"
            and latest.computed_at.astimezone(UTC).date() < now.astimezone(UTC).date()
        ):
            status, message = "stale", "Прогноз устарел; выполняется автоматическое обновление."
    return BatchDetails(
        **short.model_dump(),
        cheese_type=batch.cheese_type,
        initial_mass=batch.initial_mass,
        milk_fat=batch.milk_fat,
        milk_protein=batch.milk_protein,
        milk_acidity=batch.milk_acidity,
        aging_period=1 + int(elapsed_days >= 16) + int(elapsed_days >= 46),
        time_out_of_regime_minutes=time_out_of_regime(session, stays) if stays else 0,
        movements=[
            BatchMovementOut.model_validate(item, from_attributes=True) for item in movements
        ],
        history=[batch_history(session, stay) for stay in stays],
        alerts=[AlertOut.model_validate(alert, from_attributes=True) for alert in alerts],
        prediction=prediction,
        prediction_status=status,
        prediction_message=message,
        mass_loss_pct=100 * (1 - mass / batch.initial_mass) if mass is not None else None,
    )
