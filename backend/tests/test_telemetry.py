import csv
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select

from backend.app.models.telemetry import Reading
from backend.app.services import command_delivery

START = datetime(2026, 12, 1, 10, tzinfo=UTC)
FIXTURES = Path(__file__).resolve().parents[2] / "tests" / "fixtures"


def at(minute):
    return (START + timedelta(minutes=minute)).isoformat()


def reading(camera, minute, temperature, humidity=90):
    return {
        "camera_id": camera,
        "ts": at(minute),
        "temperature": temperature,
        "humidity": humidity,
    }


def fixture_readings(name):
    with (FIXTURES / f"{name}.csv").open(encoding="utf-8-sig") as stream:
        return [
            (
                {
                    "ts": datetime.fromisoformat(row["время"]).replace(tzinfo=UTC).isoformat(),
                    "camera_id": int(row["камера"]),
                    "temperature": float(row["температура_С"]),
                    "humidity": float(row["влажность_%"]),
                },
                row["аномалия"] == "да",
            )
            for row in csv.DictReader(stream)
        ]


def send(client, minute, readings):
    response = client.post("/api/v1/ingest", json={"model_now": at(minute), "readings": readings})
    assert response.status_code == 202, response.text
    return response.json()


def camera(client, camera_id):
    return next(row for row in client.get("/api/v1/cameras").json() if row["id"] == camera_id)


def alerts(client, **filters):
    return client.get("/api/v1/alerts", params=filters).json()


def test_health_and_seeded_cameras(client):
    assert client.get("/health").json() == {"status": "ok", "db": "ok"}
    rows = client.get("/api/v1/cameras").json()
    assert [row["id"] for row in rows] == [1, 2, 3]
    assert [row["status"] for row in rows] == ["no_data"] * 3

    send(client, 0, [reading(1, 0, 10), reading(2, 0, 15), reading(3, 0, 13, 82)])
    assert [row["status"] for row in client.get("/api/v1/cameras").json()] == ["ok"] * 3


def test_temperature_warning_escalation_and_recovery(client):
    readings = [row for row, _ in fixture_readings("temperature_alert")]
    send(client, 5, readings[:6])
    assert camera(client, 2)["status"] == "ok"

    send(client, 6, readings[6:7])
    warning = alerts(client, camera_id=2, status="new")
    assert len(warning) == 1
    assert warning[0]["level"] == "warning"
    assert warning[0]["started_at"] == "2026-12-01T10:01:00Z"
    assert warning[0]["value"] == 17
    assert warning[0]["violated_bound"] == "temp_max"

    send(client, 60, readings[7:61][::-1])
    assert camera(client, 2)["status"] == "warning"
    send(client, 61, readings[61:62])
    (critical,) = alerts(client, camera_id=2, level="critical")
    assert critical["id"] == warning[0]["id"]
    assert camera(client, 2)["status"] == "critical"

    send(client, 62, readings[62:])
    (resolved,) = alerts(client, camera_id=2, status="new")
    assert resolved["ended_at"] == "2026-12-01T11:02:00Z"
    assert camera(client, 2)["status"] == "ok"


def test_camera_missing_while_other_camera_sends(client):
    readings = [row for row, _ in fixture_readings("camera_offline")]
    send(client, 4, readings[:6])
    assert camera(client, 1)["status"] == "ok"
    send(client, 5, readings[6:7])
    assert camera(client, 1)["status"] == "no_data"
    assert camera(client, 1)["temperature"] is None
    (outage,) = alerts(client, camera_id=1)
    assert outage["parameter"] == "no_data"
    assert outage["started_at"] == "2026-12-01T10:05:00Z"
    assert client.get("/api/v1/cameras").json()[0]["id"] == 1

    send(client, 7, readings[7:])
    assert camera(client, 1)["status"] == "ok"
    assert alerts(client, camera_id=1)[0]["ended_at"] == "2026-12-01T10:07:00Z"


def test_anomalies_are_stored_but_do_not_create_regime_alerts(client, db_sessions):
    fixture = fixture_readings("anomalies")
    result = send(client, 5, [row for row, _ in fixture])
    assert result["anomalies"] == 3
    assert alerts(client, camera_id=2) == []
    assert camera(client, 2)["temperature"] == 15
    with db_sessions() as session:
        flags = session.scalars(select(Reading.is_anomaly).order_by(Reading.ts)).all()
    assert flags == [is_anomaly for _, is_anomaly in fixture]


@pytest.mark.parametrize(
    "bad_rows",
    [
        [],
        [reading(99, 0, 15)],
        [reading(2, 1, 15)],
        [reading(2, 0, "NaN")],
        [reading(2, 0, True)],
        [dict(reading(2, 0, 15), ts="2026-12-01")],
    ],
)
def test_invalid_batch_keeps_database_unchanged(client, bad_rows):
    response = client.post("/api/v1/ingest", json={"model_now": at(0), "readings": bad_rows})
    assert response.status_code == 400
    assert "detail" in response.json()
    assert send(client, 0, [reading(2, 0, 15)])["accepted"] == 1


def test_unknown_camera_rolls_back_whole_batch(client):
    row = reading(2, 0, 15)
    invalid = [row, reading(99, 0, 15)]
    assert (
        client.post("/api/v1/ingest", json={"model_now": at(0), "readings": invalid}).status_code
        == 400
    )
    assert camera(client, 2)["temperature"] is None
    assert send(client, 0, [row])["accepted"] == 1


def test_retries_duplicate_keys_and_clock_does_not_go_backward(client):
    row = reading(2, 2, 15)
    other_offset = dict(row, ts="2026-12-01T13:02:00+03:00")
    first = send(client, 2, [row, other_offset])
    assert first["accepted"] == first["duplicates"] == 1
    assert send(client, 2, [row])["duplicates"] == 1
    late = send(client, 1, [reading(2, 1, 11)])
    assert late["accepted"] == 1
    assert late["model_now"] == "2026-12-01T10:02:00Z"
    assert camera(client, 2)["temperature"] == 15


def test_concurrent_retries_are_idempotent(client):
    batch = [reading(2, 0, 15)]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: send(client, 0, batch), range(2)))
    assert sorted(result["accepted"] for result in results) == [0, 1]
    assert sorted(result["duplicates"] for result in results) == [0, 1]


def test_short_gap_restarts_unconfirmed_deviation_window(client):
    send(client, 6, [reading(2, minute, 17) for minute in (0, 1, 2, 4, 5, 6)])
    assert alerts(client, camera_id=2) == []
    send(client, 9, [reading(2, minute, 17) for minute in (7, 8, 9)])
    assert alerts(client, camera_id=2)[0]["level"] == "warning"


def test_two_alert_episodes_in_one_transaction(client):
    send(client, 5, [reading(2, minute, 17) for minute in range(6)])
    send(
        client,
        12,
        [reading(2, 6, 15)] + [reading(2, minute, 17) for minute in range(7, 13)],
    )
    first, second = alerts(client, camera_id=2)
    assert first["ended_at"] is None
    assert second["ended_at"] == "2026-12-01T10:06:00Z"


def test_late_valid_reading_is_a_baseline_for_anomaly_detection(client):
    send(client, 1, [reading(2, 0, 15)])
    send(client, 1, [reading(2, 1, 14)])
    result = send(client, 2, [reading(2, 2, 20)])
    assert result["anomalies"] == 1
    assert camera(client, 2)["temperature"] == 15


def test_invalid_readings_do_not_hide_loss_of_usable_telemetry(client):
    send(client, 0, [reading(2, 0, 85)])
    assert camera(client, 2)["status"] == "no_data"
    assert alerts(client, camera_id=2) == []

    send(client, 1, [reading(2, 1, 15)])
    send(client, 6, [reading(2, 6, 85)])
    assert camera(client, 2)["temperature"] is None
    (outage,) = alerts(client, camera_id=2, status="new")
    assert outage["parameter"] == "no_data"
    assert outage["violated_bound"] is None

    send(client, 7, [reading(2, 7, 85)])
    assert alerts(client, camera_id=2, status="new")[0]["id"] == outage["id"]
    send(client, 8, [reading(2, 8, 15)])
    assert camera(client, 2)["status"] == "ok"


def test_late_timestamp_at_datetime_lower_bound(client):
    send(client, 0, [reading(2, 0, 15)])
    earliest = "0001-01-01T00:00:00Z"
    result = client.post(
        "/api/v1/ingest",
        json={
            "model_now": earliest,
            "readings": [dict(reading(2, 0, 15), ts=earliest)],
        },
    )
    assert result.status_code == 202
    assert result.json()["accepted"] == 1
    assert result.json()["model_now"] == "2026-12-01T10:00:00Z"


def test_ingest_swagger_documents_actual_validation_response(client):
    schema = client.get("/openapi.json").json()
    responses = schema["paths"]["/api/v1/ingest"]["post"]["responses"]
    assert set(responses) == {"202", "400"}
    assert responses["400"]["content"]["application/json"]["schema"]["$ref"].endswith("/ErrorOut")


def test_model_clock_is_available_before_first_batch_and_after_ingest(client):
    assert client.get("/api/v1/model-clock").json() == {
        "model_now": None,
        "history_started_at": None,
    }
    send(client, 2, [reading(2, 2, 15)])
    assert client.get("/api/v1/model-clock").json() == {
        "model_now": "2026-12-01T10:02:00Z",
        "history_started_at": "2026-12-01T10:02:00Z",
    }
    send(client, 0, [reading(2, 0, 15)])
    assert client.get("/api/v1/model-clock").json() == {
        "model_now": "2026-12-01T10:02:00Z",
        "history_started_at": "2026-12-01T10:00:00Z",
    }


def test_control_delivers_issue_and_release_once_even_when_batches_repeat(client, monkeypatch):
    delivered = []
    monkeypatch.setattr(
        command_delivery,
        "send_command",
        lambda http, camera_id, event: delivered.append((camera_id, event)),
    )
    row = reading(2, 1, 17.5)
    assert send(client, 1, [row])["commands_issued"] == 1
    assert camera(client, 2)["status"] == "ok"  # Equipment reacts before the alert window.
    assert send(client, 1, [row])["commands_issued"] == 0
    assert send(client, 2, [reading(2, 2, 85)])["commands_issued"] == 0
    (active,) = client.get("/api/v1/cameras/2/commands?active=true").json()
    assert active["type"] == "cool"
    assert active["issued_delivered"]

    send(client, 3, [reading(2, 3, 16)])
    (row,) = client.get("/api/v1/cameras/2/commands").json()
    assert row["released_at"] == "2026-12-01T10:03:00Z"
    assert row["released_delivered"]
    assert client.get("/api/v1/cameras/2/commands?active=true").json() == []
    assert [(camera_id, event.enabled) for camera_id, event in delivered] == [(2, True), (2, False)]
    assert {event.command_id for _, event in delivered} == {row["id"]}


def test_delivery_failure_keeps_command_for_retry(client, monkeypatch):
    def unavailable(*args):
        raise httpx.ConnectError("emulator offline")

    monkeypatch.setattr(command_delivery, "send_command", unavailable)
    row = reading(2, 1, 17.5)
    assert send(client, 1, [row])["commands_issued"] == 1
    path = "/api/v1/cameras/2/commands"
    assert client.get(path).json()[0]["issued_delivered"] is False

    calls = []
    monkeypatch.setattr(command_delivery, "send_command", lambda *args: calls.append(args))
    assert send(client, 1, [row])["commands_issued"] == 0
    assert len(calls) == 1
    assert client.get(path).json()[0]["issued_delivered"] is True


def test_control_switches_opposing_actions_and_reopens_a_previous_type(client):
    rows = [reading(2, 0, 17, 93), reading(2, 1, 13, 87), reading(2, 2, 17, 93)]
    assert send(client, 2, rows)["commands_issued"] == 6
    path = "/api/v1/cameras/2/commands"
    active = client.get(path, params={"active": True}).json()
    assert {row["type"] for row in active} == {"cool", "dehumidify"}
    assert len(client.get(path).json()) == 6


def test_camera_history_keeps_anomalies_when_downsampling_and_returns_regime(client):
    rows = [reading(2, 0, 15), reading(2, 1, 85), reading(2, 2, 17), reading(2, 3, 15.5)]
    send(client, 3, rows)
    path = "/api/v1/cameras/2/readings"
    response = client.get(path, params={"from": at(0), "to": at(3), "step": 3})
    assert response.status_code == 200, response.text
    result = response.json()
    assert [point["ts"] for point in result["points"]] == [
        "2026-12-01T10:01:00Z",
        "2026-12-01T10:02:00Z",
        "2026-12-01T10:03:00Z",
    ]
    assert [point["is_anomaly"] for point in result["points"]] == [True, False, False]
    assert result["regimes"][0]["temp_max"] == 16
    assert client.get(path, params={"from": at(3), "to": at(0)}).status_code == 400
    assert (
        client.get(path.replace("/2/", "/99/"), params={"from": at(0), "to": at(3)}).status_code
        == 404
    )


def test_operator_can_process_alert_after_cooling_has_restored_the_regime(client):
    send(client, 5, [reading(2, minute, 17) for minute in range(6)])
    (incident,) = alerts(client, camera_id=2)
    path = f"/api/v1/alerts/{incident['id']}"
    send(client, 6, [reading(2, 6, 16)])
    assert camera(client, 2)["status"] == "ok"

    response = client.post(f"{path}/ack")
    assert response.status_code == 200
    assert response.json()["status"] == "acked"
    assert response.json()["acked_at"] == "2026-12-01T10:06:00Z"
    assert client.post(f"{path}/ack").json() == response.json()

    response = client.post(f"{path}/comments", json={"text": " Температура вернулась в режим. "})
    assert response.status_code == 201
    assert response.json()["comment"] == "Температура вернулась в режим."
    assert response.json()["comments"][0]["id"] > 0

    send(client, 7, [reading(2, 7, 16)])
    response = client.post(f"{path}/close", json={"comment": "Работа завершена."})
    assert response.status_code == 200
    closed = response.json()
    assert closed["status"] == "closed"
    assert closed["ended_at"] == "2026-12-01T10:06:00Z"
    assert closed["closed_at"] == "2026-12-01T10:07:00Z"
    assert [item["text"] for item in closed["comments"]] == [
        "Температура вернулась в режим.",
        "Работа завершена.",
    ]
    assert [item["created_at"] for item in closed["comments"]] == [
        "2026-12-01T10:06:00Z",
        "2026-12-01T10:07:00Z",
    ]
    assert alerts(client, camera_id=2, status="closed") == [closed]
    assert client.post(f"{path}/ack").status_code == 409
    assert client.post(f"{path}/close", json={"comment": "Повтор."}).status_code == 409
    assert alerts(client, camera_id=2, status="closed") == [closed]


def test_closing_workflow_does_not_hide_unresolved_condition(client):
    send(client, 5, [reading(2, minute, 17) for minute in range(6)])
    (incident,) = alerts(client, camera_id=2)
    path = f"/api/v1/alerts/{incident['id']}"
    assert client.post(f"{path}/close").json()["ended_at"] is None

    send(client, 60, [reading(2, minute, 17) for minute in range(6, 61)])
    assert camera(client, 2)["status"] == "critical"
    (current,) = alerts(client, camera_id=2)
    assert current["id"] == incident["id"]
    assert current["status"] == "closed"
    assert current["level"] == "critical"
    send(client, 61, [reading(2, 61, 15)])
    assert camera(client, 2)["status"] == "ok"
    (resolved,) = alerts(client, camera_id=2)
    assert resolved["closed_at"] == "2026-12-01T10:05:00Z"
    assert resolved["ended_at"] == "2026-12-01T11:01:00Z"


def test_comment_errors_and_parallel_writes(client):
    for action, body in (("ack", None), ("close", None), ("comments", {"text": "Текст"})):
        assert client.post(f"/api/v1/alerts/999/{action}", json=body).status_code == 404

    send(client, 5, [reading(2, minute, 17) for minute in range(6)])
    (incident,) = alerts(client, camera_id=2)
    path = f"/api/v1/alerts/{incident['id']}/comments"
    for text in (" \t ", "а" * 1001, "Текст\x00после нуля"):
        assert client.post(path, json={"text": text}).status_code == 422

    close_path = f"/api/v1/alerts/{incident['id']}/close"
    assert client.post(close_path, json={"comment": "Текст\x00"}).status_code == 422
    assert alerts(client, camera_id=2)[0]["status"] == "new"

    def comment(text):
        return client.post(path, json={"text": text}).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(comment, ["Первый", "Второй"])) == [201, 201]
    (saved,) = alerts(client, camera_id=2, limit=1)
    assert {row["text"] for row in saved["comments"]} == {"Первый", "Второй"}
    assert saved["comment"] == saved["comments"][-1]["text"]


def test_batch_registration_and_recorded_exposure(client):
    send(client, 1, [reading(1, 0, 10), reading(2, 0, 17), reading(2, 1, 85)])
    payload = {
        "number": "Приёмка-02",
        "cheese_type": "Голландский",
        "started_at": "2026-11-14T10:00:00Z",
        "camera_id": 2,
        "initial_mass": 12,
        "milk_fat": 3.8,
        "milk_protein": 3.2,
        "milk_acidity": 18,
    }
    created = client.post("/api/v1/batches", json=payload)
    assert created.status_code == 201, created.text
    identifier = created.json()["id"]
    assert client.post("/api/v1/batches", json=payload).status_code == 409
    assert client.post("/api/v1/batches", json={**payload, "camera_id": 4}).status_code == 400
    assert (
        client.post("/api/v1/batches", json={**payload, "started_at": at(100)}).status_code == 400
    )
    send(client, 8, [reading(2, minute, 17) for minute in range(2, 8)] + [reading(2, 8, 15)])
    result = client.get(f"/api/v1/batches/{identifier}").json()
    assert result["aging_period"] == 2
    assert 17 < result["age_days"] < 18
    assert result["time_out_of_regime_minutes"] == 7
    assert result["milk_protein"] == 3.2
    assert len(result["alerts"]) == 1
    assert result["history"][0]["from"] == "2026-12-01T10:00:00Z"
    assert any(point["is_anomaly"] for point in result["history"][0]["points"])
    assert camera(client, 2)["batches_count"] == 1
    assert client.get("/api/v1/cameras/2/batches?status=active").json()[0]["id"] == identifier
