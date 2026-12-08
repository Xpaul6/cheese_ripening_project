from datetime import datetime, timedelta

from backend.app.models.telemetry import Alert, CameraRuleState, Regime
from backend.app.schemas.telemetry import ReadingIn

MINUTE = timedelta(minutes=1)
WARNING_AFTER = 5 * MINUTE
CRITICAL_AFTER = 60 * MINUTE


def is_anomaly(
    reading: ReadingIn, previous_at: datetime | None, previous_temp: float | None
) -> bool:
    if not -10 <= reading.temperature <= 40 or not 0 <= reading.humidity <= 100:
        return True
    return (
        previous_at is not None
        and previous_temp is not None
        and reading.ts - previous_at <= MINUTE
        and abs(reading.temperature - previous_temp) > 5
    )


class AlertRules:
    def __init__(self, alerts: list[Alert], started_at: datetime):
        self.active = {(alert.camera_id, alert.parameter): alert for alert in alerts}
        self.started_at = started_at
        self.created: list[Alert] = []

    def advance(
        self, state: CameraRuleState, ts: datetime, *, valid_reading_arrived: bool = False
    ) -> None:
        last_valid_at = state.last_valid_at or self.started_at
        silence = ts - last_valid_at
        # A usable reading present exactly at the deadline takes precedence over a timeout.
        if silence > WARNING_AFTER or (silence == WARNING_AFTER and not valid_reading_arrived):
            deadline = last_valid_at + WARNING_AFTER
            self.close(state.camera_id, "temperature", deadline)
            self.close(state.camera_id, "humidity", deadline)
            state.temperature_since = state.humidity_since = None
            if (state.camera_id, "no_data") not in self.active:
                self.open(state.camera_id, "no_data", deadline)

        if valid_reading_arrived:
            self.close(state.camera_id, "no_data", ts)

    def apply_reading(
        self, state: CameraRuleState, reading: ReadingIn, regime: Regime | None
    ) -> None:
        if state.last_valid_at is None or reading.ts - state.last_valid_at > MINUTE:
            state.temperature_since = state.humidity_since = None
        state.last_valid_at = reading.ts
        state.temperature = reading.temperature
        state.humidity = reading.humidity

        if regime is None:
            return

        state.temperature_since = self.apply_parameter(
            state.camera_id,
            "temperature",
            reading.ts,
            reading.temperature,
            regime.temp_min,
            regime.temp_max,
            "temp",
            state.temperature_since,
        )
        state.humidity_since = self.apply_parameter(
            state.camera_id,
            "humidity",
            reading.ts,
            reading.humidity,
            regime.rh_min,
            regime.rh_max,
            "rh",
            state.humidity_since,
        )

    def apply_parameter(
        self,
        camera_id: int,
        parameter: str,
        ts: datetime,
        value: float,
        minimum: float,
        maximum: float,
        bound_prefix: str,
        since: datetime | None,
    ) -> datetime | None:
        if minimum <= value <= maximum:
            self.close(camera_id, parameter, ts)
            return None

        since = since or ts
        duration = ts - since
        alert = self.active.get((camera_id, parameter))
        if alert is None and duration >= WARNING_AFTER:
            bound = f"{bound_prefix}_min" if value < minimum else f"{bound_prefix}_max"
            alert = self.open(camera_id, parameter, since, value, bound)
        if alert is not None and duration >= CRITICAL_AFTER:
            alert.level = "critical"
        return since

    def open(
        self,
        camera_id: int,
        parameter: str,
        ts: datetime,
        value: float | None = None,
        bound: str | None = None,
    ) -> Alert:
        alert = Alert(
            camera_id=camera_id,
            parameter=parameter,
            level="warning",
            status="new",
            started_at=ts,
            value=value,
            violated_bound=bound,
        )
        self.active[camera_id, parameter] = alert
        self.created.append(alert)
        return alert

    def close(self, camera_id: int, parameter: str, ts: datetime) -> None:
        alert = self.active.pop((camera_id, parameter), None)
        if alert is not None:
            alert.status = "closed"
            alert.ended_at = ts
