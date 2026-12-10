from datetime import UTC, datetime, timedelta

from backend.app.jobs.watchdog import advance_after_silence
from backend.app.models.telemetry import ModelClock

START = datetime(2026, 12, 1, 10, tzinfo=UTC)


def ingest(client, model_now, temperature=15):
    response = client.post(
        "/api/v1/ingest",
        json={
            "model_now": model_now.isoformat(),
            "readings": [
                {
                    "camera_id": camera,
                    "ts": model_now.isoformat(),
                    "temperature": value,
                    "humidity": humidity,
                }
                for camera, value, humidity in [(1, 10, 90), (2, temperature, 90), (3, 13, 82)]
            ],
        },
    )
    assert response.status_code == 202, response.text


def test_watchdog_advances_model_clock_then_recovers_every_camera(client, db_sessions):
    ingest(client, START)
    with db_sessions.begin() as session:
        clock = session.get_one(ModelClock, 1)
        received = clock.last_batch_received_at
        assert not advance_after_silence(
            session,
            received + timedelta(seconds=2),
            grace_seconds=5,
            seconds_per_model_hour=1.25,
        )
        assert advance_after_silence(
            session,
            received + timedelta(seconds=5),
            grace_seconds=5,
            seconds_per_model_hour=1.25,
        )
    cameras = client.get("/api/v1/cameras").json()
    assert [camera["status"] for camera in cameras] == ["no_data"] * 3
    alerts = client.get("/api/v1/alerts").json()
    assert {alert["parameter"] for alert in alerts} == {"no_data"}
    assert {alert["started_at"] for alert in alerts} == {"2026-12-01T10:05:00Z"}

    forecast = datetime.fromisoformat(client.get("/api/v1/model-clock").json()["model_now"])
    assert forecast == START + timedelta(minutes=240)
    ingest(client, forecast + timedelta(minutes=1))
    assert [camera["status"] for camera in client.get("/api/v1/cameras").json()] == ["ok"] * 3
    assert all(alert["ended_at"] for alert in client.get("/api/v1/alerts").json())


def test_settings_versions_are_effective_only_for_next_readings(client):
    ingest(client, START)
    limits = {"temp_min": 15.5, "temp_max": 17, "rh_min": 88, "rh_max": 92}
    updated = client.put("/api/v1/settings/regimes/2", json=limits)
    assert updated.status_code == 200
    assert updated.json()["valid_from"] == "2026-12-01T10:00:00.000001Z"
    assert (
        client.put("/api/v1/settings/regimes/2", json={**limits, "temp_max": 12}).status_code == 422
    )
    ingest(client, START + timedelta(minutes=1), temperature=15)
    assert client.get("/api/v1/cameras/2/commands").json()[0]["type"] == "heat"
    response = client.get(
        "/api/v1/cameras/2/readings",
        params={
            "from": START.isoformat(),
            "to": (START + timedelta(minutes=1)).isoformat(),
        },
    )
    assert [regime["temp_min"] for regime in response.json()["regimes"]] == [14, 15.5]


def test_camera_can_be_added_and_disabled_without_code_changes(client):
    response = client.post(
        "/api/v1/settings/cameras",
        json={
            "name": "Камера проверки",
            "period_no": 2,
            "temp_min": 14,
            "temp_max": 16,
            "rh_min": 88,
            "rh_max": 92,
        },
    )
    assert response.status_code == 201
    camera_id = response.json()["id"]
    assert camera_id > 3
    assert len(client.get("/api/v1/cameras").json()) == 4
    assert (
        client.put(
            f"/api/v1/settings/cameras/{camera_id}/active", json={"active": False}
        ).status_code
        == 200
    )
    assert len(client.get("/api/v1/cameras").json()) == 3
