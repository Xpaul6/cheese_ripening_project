import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

from emulator.emulator import app
from emulator.scenarios import SETTINGS, Scenario, make_batch

START = datetime(2026, 12, 9, 10, tzinfo=UTC)


DEMO_CAMERAS = [
    {
        "id": 2,
        "temperature": 17.5,
        "humidity": 90,
        "regime": {"camera_id": 2, "temp_min": 14, "temp_max": 16, "rh_min": 88, "rh_max": 92},
    }
]


@pytest.fixture(autouse=True)
def disable_automatic_telemetry(monkeypatch):
    monkeypatch.setenv("EMULATOR_AUTO_START", "0")


@pytest.mark.parametrize("scenario", list(Scenario))
def test_batch_matches_ingest_contract(scenario):
    cooling = (lambda minute: 17.5 - minute * 0.3) if scenario == Scenario.RESTORE_COOLING else None
    batch = make_batch(scenario, START, cooling=cooling)
    assert set(batch) == {"model_now", "readings"}
    rows = batch["readings"]
    timestamps = [datetime.fromisoformat(row["ts"]) for row in rows]
    assert timestamps == sorted(timestamps)
    assert len({(row["camera_id"], row["ts"]) for row in rows}) == len(rows)
    assert timestamps[-1] == START + timedelta(minutes=SETTINGS[scenario].minutes - 1)
    assert batch["model_now"] == timestamps[-1].isoformat()
    assert 0 < len(rows) <= 2000
    assert all(set(row) == {"camera_id", "ts", "temperature", "humidity"} for row in rows)


def test_faults_affect_only_target_cameras():
    rows = make_batch(Scenario.CONNECTION_LOSS, START)["readings"]
    assert {row["camera_id"] for row in rows} == {2, 3}
    rows = make_batch(Scenario.COOLING_FAILURE, START)["readings"]
    assert all((row["temperature"] > 16) == (row["camera_id"] == 2) for row in rows)
    rows = make_batch(Scenario.HUMIDIFIER_FAILURE, START)["readings"]
    assert all((row["humidity"] < 80) == (row["camera_id"] == 3) for row in rows)
    bad_rows = [
        row
        for row in make_batch(Scenario.BAD_READING, START)["readings"]
        if row["temperature"] > 40
    ]
    assert [(row["camera_id"], row["temperature"]) for row in bad_rows] == [(2, 85)]


def test_scenario_restarts_from_backend_clock():
    payloads = []

    def backend(request):
        if request.url.path == "/api/v1/cameras":
            return httpx.Response(200, json=DEMO_CAMERAS)
        if request.url.path == "/api/v1/settings/regimes":
            return httpx.Response(200, json=[camera["regime"] for camera in DEMO_CAMERAS])
        if request.method == "GET":
            latest = payloads[-1]["model_now"] if payloads else START.isoformat()
            return httpx.Response(200, json={"model_now": latest})
        assert request.url.path == "/api/v1/ingest"
        payload = json.loads(request.content)
        payloads.append(payload)
        return httpx.Response(202, json={"model_now": payload["model_now"]})

    for scenario in ("cooling_failure", "normal"):
        with TestClient(app) as client:
            mock = httpx.AsyncClient(
                base_url="http://backend", transport=httpx.MockTransport(backend)
            )
            app.state.backend = mock
            result = client.post(f"/demo/scenarios/{scenario}")
            assert result.status_code == 200
            assert result.json()["model_now"] == payloads[-1]["model_now"]
            client.portal.call(mock.aclose)

    assert payloads[0]["readings"][0]["ts"] == (START + timedelta(minutes=1)).isoformat()
    assert payloads[1]["readings"][0]["ts"] == (START + timedelta(minutes=7)).isoformat()


def test_backend_failure_is_reported_to_panel():
    transport = httpx.MockTransport(lambda request: httpx.Response(503))
    with TestClient(app) as client:
        mock = httpx.AsyncClient(base_url="http://backend", transport=transport)
        app.state.backend = mock
        assert client.get("/", follow_redirects=False).status_code == 307
        assert client.get("/demo/snapshot").json() == {
            "detail": "Backend вернул HTTP 503 для /api/v1/cameras",
        }
        client.portal.call(mock.aclose)


def test_recovery_requires_acknowledged_cooling_and_uses_it_after_restart():
    acknowledged = False
    cooling_rows = []

    def backend(request):
        if request.url.path == "/api/v1/cameras":
            return httpx.Response(200, json=DEMO_CAMERAS)
        if request.url.path == "/api/v1/settings/regimes":
            return httpx.Response(200, json=[camera["regime"] for camera in DEMO_CAMERAS])
        match request.url.path:
            case "/api/v1/model-clock":
                return httpx.Response(200, json={"model_now": START.isoformat()})
            case "/api/v1/cameras/2/commands":
                return httpx.Response(
                    200,
                    json=[
                        {
                            "type": "cool",
                            "id": 12,
                            "issued_delivered": acknowledged,
                            "issued_at": START.isoformat(),
                        }
                    ],
                )
            case "/api/v1/ingest":
                batch = json.loads(request.content)
                cooling_rows.extend(
                    row["temperature"] for row in batch["readings"] if row["camera_id"] == 2
                )
                return httpx.Response(202, json={"model_now": batch["model_now"]})
        raise AssertionError(request.url)

    with TestClient(app) as client:
        mock = httpx.AsyncClient(base_url="http://backend", transport=httpx.MockTransport(backend))
        app.state.backend = mock
        assert client.post("/demo/scenarios/restore_cooling").status_code == 409
        acknowledged = True
        assert client.post("/demo/scenarios/restore_cooling").status_code == 200
        assert cooling_rows == [16.85, 16.2, 16, 16, 16]
        client.portal.call(mock.aclose)


@pytest.mark.parametrize("release_delay", [0, 3])
def test_late_command_event_does_not_override_release(release_delay):
    issued = {"command_id": 12, "type": "cool", "enabled": True, "ts": START.isoformat()}
    released = {
        **issued,
        "enabled": False,
        "ts": (START + timedelta(minutes=release_delay)).isoformat(),
    }

    with TestClient(app) as client:
        path = "/emu/2/command"
        assert client.post(path, json=issued).status_code == 204
        assert client.post(path, json=released).status_code == 204
        assert client.post(path, json=issued).status_code == 204
        assert app.state.command_events[2, "cool"].enabled is False


def test_first_batch_after_database_reset_discards_old_command_order():
    old_event = {
        "command_id": 45,
        "type": "cool",
        "enabled": False,
        "ts": "2090-01-01T10:00:00Z",
    }

    def backend(request):
        if request.url.path == "/api/v1/cameras":
            return httpx.Response(200, json=DEMO_CAMERAS)
        if request.url.path == "/api/v1/settings/regimes":
            return httpx.Response(200, json=[camera["regime"] for camera in DEMO_CAMERAS])
        if request.method == "GET":
            return httpx.Response(200, json={"model_now": None})
        return httpx.Response(202, json={})

    with TestClient(app) as client:
        mock = httpx.AsyncClient(base_url="http://backend", transport=httpx.MockTransport(backend))
        app.state.backend = mock
        assert client.post("/emu/2/command", json=old_event).status_code == 204
        assert client.post("/demo/scenarios/normal").status_code == 200
        assert app.state.command_events == {}
        client.portal.call(mock.aclose)


def test_all_period_starts_at_first_persisted_sample_even_if_inserted_late():
    oldest = START - timedelta(minutes=10)

    def backend(request):
        match request.url.path:
            case "/api/v1/model-clock":
                return httpx.Response(
                    200,
                    json={
                        "model_now": START.isoformat(),
                        "history_started_at": oldest.isoformat(),
                    },
                )
            case "/api/v1/cameras/2/commands":
                return httpx.Response(200, json=[])
            case "/api/v1/cameras/2/readings":
                assert request.url.params["from"] == oldest.isoformat()
                return httpx.Response(200, json={"points": [], "regimes": []})
        raise AssertionError(request.url)

    with TestClient(app) as client:
        mock = httpx.AsyncClient(base_url="http://backend", transport=httpx.MockTransport(backend))
        app.state.backend = mock
        assert client.get("/demo/cameras/2?period=all").status_code == 200
        client.portal.call(mock.aclose)


def test_alert_actions_forward_payload_and_conflict():
    def backend(request):
        assert request.method == "POST"
        assert request.url.path.startswith("/api/v1/alerts/12/")
        if request.url.path.endswith("/comments"):
            assert json.loads(request.content) == {"text": "Проверено"}
            return httpx.Response(201, json={"id": 12, "comment": "Проверено"})
        return httpx.Response(409, json={"detail": "Оповещение уже закрыто"})

    with TestClient(app) as client:
        mock = httpx.AsyncClient(base_url="http://backend", transport=httpx.MockTransport(backend))
        app.state.backend = mock
        response = client.post("/demo/alerts/12/comments", json={"text": "Проверено"})
        assert response.status_code == 200
        assert response.json()["comment"] == "Проверено"
        response = client.post("/demo/alerts/12/ack")
        assert response.status_code == 409
        assert response.json()["detail"] == "Оповещение уже закрыто"
        client.portal.call(mock.aclose)


@pytest.mark.parametrize(
    ("type_", "temperature", "humidity", "index", "values"),
    [
        ("cool", 17.5, 90, "temperature", [16.85, 16.2, 15.55]),
        ("heat", 12, 90, "temperature", [12.65, 13.3, 13.95]),
        ("humidify", 15, 85, "humidity", [86, 87, 88]),
        ("dehumidify", 15, 95, "humidity", [94, 93, 92]),
    ],
)
def test_autonomous_equipment_moves_reading_towards_regime(
    type_, temperature, humidity, index, values
):
    from emulator.autonomous import make_live_batch

    camera = {
        "id": 2,
        "temperature": temperature,
        "humidity": humidity,
        "regime": {"temp_min": 14, "temp_max": 16, "rh_min": 88, "rh_max": 92},
    }
    batch = make_live_batch(START, 3, [camera], {2: {type_}}, Scenario.NORMAL)
    assert [row[index] for row in batch["readings"]] == values


def test_bad_sensor_sample_preserves_existing_cooling_failure():
    sent = []
    calls = []

    def backend(request):
        match request.url.path:
            case "/api/v1/model-clock":
                return httpx.Response(200, json={"model_now": START.isoformat()})
            case "/api/v1/cameras":
                return httpx.Response(200, json=DEMO_CAMERAS)
            case "/api/v1/settings/regimes":
                return httpx.Response(200, json=[item["regime"] for item in DEMO_CAMERAS])
            case "/api/v1/cameras/2/commands":
                calls.append(request.url.params["actuator_state"])
                # Backend release is pending, while the emulator still has the enable event.
                return httpx.Response(200, json=[{"type": "cool", "released_delivered": False}])
            case "/api/v1/ingest":
                batch = json.loads(request.content)
                sent.append(
                    [row["temperature"] for row in batch["readings"] if row["camera_id"] == 2]
                )
                return httpx.Response(202, json={"model_now": batch["model_now"]})
        raise AssertionError(request.url)

    with TestClient(app) as client:
        mock = httpx.AsyncClient(base_url="http://backend", transport=httpx.MockTransport(backend))
        app.state.backend = mock
        assert client.post("/demo/scenarios/cooling_failure").status_code == 200
        assert client.post("/demo/scenarios/bad_reading").status_code == 200
        assert app.state.telemetry.fault == Scenario.COOLING_FAILURE
        client.portal.call(mock.aclose)

    assert sent[-1] == [17.5, 85, 17.5]
    assert calls == ["true"]
