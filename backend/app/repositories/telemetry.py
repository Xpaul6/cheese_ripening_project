from collections import defaultdict
from datetime import datetime

from sqlalchemy import select, tuple_
from sqlalchemy.orm import Session

from backend.app.models.telemetry import Alert, Camera, CameraRuleState, Reading, Regime
from backend.app.schemas.telemetry import ReadingIn


def active_cameras(session: Session) -> list[tuple[Camera, CameraRuleState]]:
    return [
        (camera, state)
        for camera, state in session.execute(
            select(Camera, CameraRuleState)
            .join(CameraRuleState, Camera.id == CameraRuleState.camera_id)
            .where(Camera.active.is_(True))
            .order_by(Camera.id)
        )
    ]


def regimes_by_camera(session: Session, through: datetime) -> dict[int, list[Regime]]:
    result: dict[int, list[Regime]] = defaultdict(list)
    for regime in session.scalars(
        select(Regime).where(Regime.valid_from <= through).order_by(Regime.valid_from.desc())
    ):
        result[regime.camera_id].append(regime)
    return result


def active_alerts(session: Session) -> list[Alert]:
    return list(session.scalars(select(Alert).where(Alert.status != "closed")))


def existing_readings(session: Session, readings: list[ReadingIn]) -> set[tuple[int, datetime]]:
    keys = {(reading.camera_id, reading.ts) for reading in readings}
    return {
        (camera_id, ts)
        for camera_id, ts in session.execute(
            select(Reading.camera_id, Reading.ts).where(
                tuple_(Reading.camera_id, Reading.ts).in_(keys)
            )
        )
    }


def previous_valid_reading(
    session: Session,
    camera_id: int,
    ts: datetime,
    since: datetime,
) -> Reading | None:
    return session.scalar(
        select(Reading)
        .where(
            Reading.camera_id == camera_id,
            Reading.ts < ts,
            Reading.ts >= since,
            Reading.is_anomaly.is_(False),
        )
        .order_by(Reading.ts.desc())
        .limit(1)
    )
