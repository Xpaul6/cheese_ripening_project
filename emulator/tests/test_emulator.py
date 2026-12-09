import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

from emulator.emulator import app
from emulator.scenarios import SETTINGS, Scenario, make_batch

START = datetime(2026, 12, 9, 10, tzinfo=UTC)


@pytest.mark.parametrize("scenario", list(Scenario))
def test_batch_matches_ingest_contract(scenario):
    batch = make_batch(scenario, START)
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
        assert client.get("/").status_code == 200
        assert client.get("/demo/snapshot").json() == {
            "detail": "Backend вернул HTTP 503 для /api/v1/cameras",
        }
        client.portal.call(mock.aclose)
