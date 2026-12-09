from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum


class Scenario(StrEnum):
    NORMAL = "normal"
    COOLING_FAILURE = "cooling_failure"
    LONG_COOLING_FAILURE = "long_cooling_failure"
    HUMIDIFIER_FAILURE = "humidifier_failure"
    CONNECTION_LOSS = "connection_loss"
    BAD_READING = "bad_reading"
    RESTORE_COOLING = "restore_cooling"


@dataclass(frozen=True)
class ScenarioSettings:
    minutes: int
    offline_camera: int | None = None
    temperature_override: tuple[int, float] | None = None
    humidity_override: tuple[int, float] | None = None
    bad_sample: bool = False


SETTINGS = {
    Scenario.NORMAL: ScenarioSettings(minutes=1),
    Scenario.COOLING_FAILURE: ScenarioSettings(minutes=6, temperature_override=(2, 17.5)),
    Scenario.LONG_COOLING_FAILURE: ScenarioSettings(minutes=61, temperature_override=(2, 17.5)),
    Scenario.HUMIDIFIER_FAILURE: ScenarioSettings(minutes=6, humidity_override=(3, 77)),
    Scenario.CONNECTION_LOSS: ScenarioSettings(minutes=6, offline_camera=1),
    Scenario.BAD_READING: ScenarioSettings(minutes=3, bad_sample=True),
    Scenario.RESTORE_COOLING: ScenarioSettings(minutes=5),
}

NORMAL_READINGS = {1: (10, 90), 2: (15, 90), 3: (13, 82.5)}


def make_batch(
    scenario: Scenario,
    first_minute: datetime,
    *,
    cooling: Callable[[int], float] | None = None,
    regimes: dict[int, dict] | None = None,
) -> dict:
    settings = SETTINGS[scenario]
    if scenario == Scenario.RESTORE_COOLING and cooling is None:
        raise ValueError("Для восстановления требуется действующая команда охлаждения")
    normal = (
        NORMAL_READINGS
        if regimes is None
        else {
            camera_id: (
                (regime["temp_min"] + regime["temp_max"]) / 2,
                (regime["rh_min"] + regime["rh_max"]) / 2,
            )
            for camera_id, regime in regimes.items()
        }
    )
    rows = []
    for minute in range(settings.minutes):
        timestamp = first_minute + timedelta(minutes=minute)
        for camera_id, (temperature, humidity) in normal.items():
            if camera_id == settings.offline_camera:
                continue
            if settings.temperature_override and camera_id == settings.temperature_override[0]:
                temperature = (
                    settings.temperature_override[1]
                    if regimes is None
                    else min(
                        40,
                        regimes[camera_id]["temp_max"] + 1.5,
                    )
                )
            if settings.humidity_override and camera_id == settings.humidity_override[0]:
                humidity = (
                    settings.humidity_override[1]
                    if regimes is None
                    else max(
                        0,
                        regimes[camera_id]["rh_min"] - 3,
                    )
                )
            if cooling is not None and camera_id == 2:
                temperature = cooling(minute + 1)
            if settings.bad_sample and camera_id == 2 and minute == 1:
                temperature = 85
            rows.append(
                dict(
                    camera_id=camera_id,
                    ts=timestamp.isoformat(),
                    temperature=temperature,
                    humidity=humidity,
                )
            )
    return {"model_now": timestamp.isoformat(), "readings": rows}
