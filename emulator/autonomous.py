from dataclasses import dataclass
from datetime import datetime, timedelta
from random import Random

from emulator.scenarios import Scenario


@dataclass
class TelemetryState:
    running: bool
    interval: float
    minutes: int
    next_tick: float
    fault: Scenario = Scenario.NORMAL


def drift(
    value: float | None, low: float, high: float, direction: int, step: float, noise: float
) -> float:
    midpoint = (low + high) / 2
    if value is not None and direction > 0 and value < low:
        return round(min(midpoint, value + step), 2)
    if value is not None and direction < 0 and value > high:
        return round(max(midpoint, value - step), 2)
    return round(min(high, max(low, midpoint + noise)), 2)


def make_live_batch(
    first: datetime,
    minutes: int,
    cameras: list[dict],
    active_commands: dict[int, set[str]],
    fault: Scenario,
) -> dict:
    random = Random(int(first.timestamp()))
    positions = {camera["id"]: (camera["temperature"], camera["humidity"]) for camera in cameras}
    rows = []
    for minute in range(minutes):
        ts = (first + timedelta(minutes=minute)).isoformat()
        for camera in cameras:
            camera_id = camera["id"]
            if camera_id == 1 and fault == Scenario.CONNECTION_LOSS:
                continue
            regime = camera.get("regime")
            if regime is None:
                continue
            commands = active_commands.get(camera_id, set())
            current_temp, current_humidity = positions[camera_id]
            temperature = drift(
                current_temp,
                regime["temp_min"],
                regime["temp_max"],
                int("heat" in commands) - int("cool" in commands),
                0.65,
                random.uniform(-0.2, 0.2),
            )
            humidity = drift(
                current_humidity,
                regime["rh_min"],
                regime["rh_max"],
                int("humidify" in commands) - int("dehumidify" in commands),
                1.0,
                random.uniform(-0.35, 0.35),
            )
            if camera_id == 2 and fault in (
                Scenario.COOLING_FAILURE,
                Scenario.LONG_COOLING_FAILURE,
            ):
                temperature = min(40, regime["temp_max"] + 1.5)
            if camera_id == 3 and fault == Scenario.HUMIDIFIER_FAILURE:
                humidity = max(0, regime["rh_min"] - 3)
            positions[camera_id] = temperature, humidity
            rows.append(
                dict(camera_id=camera_id, ts=ts, temperature=temperature, humidity=humidity)
            )
    return {"model_now": ts, "readings": rows}
