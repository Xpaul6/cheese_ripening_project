from datetime import UTC, datetime

from sqlalchemy.orm import Session

from backend.app.models.telemetry import ModelClock, Reading
from backend.app.repositories.telemetry import (
    active_alerts,
    active_cameras,
    existing_readings,
    previous_valid_reading,
    regimes_by_camera,
)
from backend.app.rules.control import ControlRules
from backend.app.rules.telemetry import MINUTE, AlertRules, is_anomaly
from backend.app.schemas.telemetry import IngestRequest, IngestResponse


class InvalidBatch(ValueError):
    pass


def ingest(session: Session, batch: IngestRequest) -> IngestResponse:
    # Ingest transactions share this lock so retries and competing batches see committed state.
    clock = session.get_one(ModelClock, 1, with_for_update=True)
    states = {camera.id: state for camera, state in active_cameras(session)}
    if any(reading.camera_id not in states for reading in batch.readings):
        raise InvalidBatch("Батч содержит неизвестную или неактивную камеру")
    if any(reading.ts > batch.model_now for reading in batch.readings):
        raise InvalidBatch("Время показания превышает model_now")

    readings = sorted(batch.readings, key=lambda reading: (reading.ts, reading.camera_id))
    through = max(clock.model_now or batch.model_now, batch.model_now)
    if clock.started_at is None:
        clock.started_at = readings[0].ts
    rules = AlertRules(active_alerts(session), clock.started_at)
    control = ControlRules(session)
    regimes = regimes_by_camera(session, through)
    seen = existing_readings(session, readings)
    accepted = anomalies = duplicates = 0

    for reading in readings:
        key = (reading.camera_id, reading.ts)
        if key in seen:
            duplicates += 1
            continue
        seen.add(key)
        state = states[reading.camera_id]
        late = clock.model_now is not None and reading.ts <= clock.model_now

        previous_at, previous_temp = state.last_valid_at, state.temperature
        if clock.model_now is not None and (
            late or previous_at is None or previous_at < clock.model_now
        ):
            previous = previous_valid_reading(
                session,
                reading.camera_id,
                reading.ts,
                reading.ts - min(MINUTE, reading.ts - MIN_MODEL_TIME),
            )
            previous_at = previous.ts if previous else None
            previous_temp = previous.temperature if previous else None
        anomaly = is_anomaly(reading, previous_at, previous_temp)

        session.add(Reading(**reading.model_dump(), is_anomaly=anomaly))
        accepted += 1
        anomalies += int(anomaly)
        if not late:
            rules.advance(state, reading.ts, valid_reading_arrived=not anomaly)
            if not anomaly:
                regime = next(
                    (item for item in regimes[reading.camera_id] if item.valid_from <= reading.ts),
                    None,
                )
                rules.apply_reading(state, reading, regime)
                if regime is not None:
                    control.apply_reading(reading, regime)

    for state in states.values():
        rules.advance(state, through)
    session.add_all(rules.created)
    session.add_all(control.created)
    clock.model_now = through
    if clock.last_batch_model_now is None or batch.model_now > clock.last_batch_model_now:
        clock.last_batch_model_now = batch.model_now
        clock.last_batch_received_at = datetime.now(UTC)

    return IngestResponse(
        accepted=accepted,
        anomalies=anomalies,
        duplicates=duplicates,
        alerts_created=len(rules.created),
        commands_issued=len(control.created),
        model_now=through,
    )


INITIAL_REGIME_DATE = datetime(1970, 1, 1, tzinfo=UTC)
MIN_MODEL_TIME = datetime.min.replace(tzinfo=UTC)
