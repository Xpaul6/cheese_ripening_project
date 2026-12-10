from datetime import datetime, timedelta

from sqlalchemy import bindparam, func, select
from sqlalchemy.orm import Session

from backend.app.models.telemetry import TIMESTAMP, Reading, Regime
from backend.app.schemas.telemetry import ReadingPointOut, ReadingsSeriesOut, RegimeOut


def reading_series(
    session: Session,
    camera_id: int,
    since: datetime,
    until: datetime,
    step: int,
    *,
    end_exclusive: bool = False,
) -> ReadingsSeriesOut:
    bucket = func.date_bin(
        timedelta(minutes=step),
        Reading.ts,
        bindparam("origin", since, type_=TIMESTAMP),
    )
    end_condition = Reading.ts < until if end_exclusive else Reading.ts <= until
    samples = (
        select(Reading)
        .where(Reading.camera_id == camera_id, Reading.ts >= since, end_condition)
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
        .where(Regime.camera_id == camera_id, Regime.valid_from > since, Regime.valid_from <= until)
        .order_by(Regime.valid_from)
    )
    regimes = [first_regime] if first_regime is not None else []
    regimes.extend(later_regimes)
    return ReadingsSeriesOut(
        camera_id=camera_id,
        points=[ReadingPointOut.model_validate(point, from_attributes=True) for point in points],
        regimes=[RegimeOut.model_validate(regime, from_attributes=True) for regime in regimes],
    )
