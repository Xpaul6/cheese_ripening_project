from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import func, select, text

from backend.app.jobs.predictions import LOCK_KEY, refresh_due_batches
from backend.app.models.batches import Batch, BatchMovement
from backend.app.models.predictions import BatchDailyFeature, MassCheck, Prediction, PredictionState
from backend.app.models.telemetry import Alert, ModelClock, Reading, Regime
from backend.app.services.daily_features import aggregate_daily_features

START = datetime(2026, 11, 1, tzinfo=UTC)


def history(db_sessions, days=2, *, missing_day=None):
    with db_sessions.begin() as session:
        batch = Batch(
            number="ML-TEST",
            cheese_type="Голландский",
            started_at=START,
            current_camera_id=2,
            initial_mass=10,
            milk_fat=3.5,
            milk_protein=3.2,
            milk_acidity=18,
            status="active",
        )
        session.add(batch)
        session.flush()
        session.add(BatchMovement(batch_id=batch.id, moved_at=START, camera_id=2))
        session.get_one(ModelClock, 1).model_now = START + timedelta(days=days, hours=2)
        readings = [
            dict(
                camera_id=2,
                ts=START + timedelta(days=day, minutes=minute),
                temperature=17 if minute < 60 else 15,
                humidity=93 if minute < 120 else 90,
                is_anomaly=(minute == 10),
            )
            for day in range(days)
            if day != missing_day
            for minute in range(1440)
        ]
        session.bulk_insert_mappings(Reading, readings)
        return batch.id


def prediction(batch_id, now):
    return {
        "batch_id": batch_id,
        "computed_at": now.isoformat(),
        "ready_date": (now.date() + timedelta(days=5)).isoformat(),
        "days_left": 5,
        "risk_level": "medium",
        "probabilities": {"low": 0.1, "medium": 0.8, "high": 0.1},
        "top_factors": [
            {"feature": "hours_out_temp_7d", "impact": 1.2, "direction": "increases_risk"}
        ],
    }


def test_validity_interval_survives_sql_and_card(client, db_sessions):
    batch_id = history(db_sessions)
    now = START + timedelta(days=2, hours=2)
    raw = prediction(batch_id, now)
    raw.update(
        validity="in_domain",
        validity_reasons=[],
        ready_date_interval={
            "lower": (now.date() + timedelta(days=3)).isoformat(),
            "upper": (now.date() + timedelta(days=8)).isoformat(),
            "confidence": 0.9,
            "method": "split_conformal_max_residual_per_batch",
            "scope": "simultaneous_ages_7_42",
        },
    )
    refresh_due_batches(db_sessions, predictor=lambda _: (raw, "interval-test"))
    card = client.get(f"/api/v1/batches/{batch_id}").json()
    assert card["prediction_status"] == "ready"
    assert card["prediction"]["validity"] == "in_domain"
    assert card["prediction"]["ready_date_interval"] == raw["ready_date_interval"]


def test_card_snapshot_does_not_block_clock_updates(client, db_sessions, monkeypatch):
    from backend.app.api import batches

    batch_id = history(db_sessions)
    original = batches.details

    def read_card(session, batch, now):
        with db_sessions.begin() as writer:
            writer.execute(text("SET LOCAL lock_timeout='200ms'"))
            writer.get_one(ModelClock, 1, with_for_update=True).model_now = now + timedelta(
                minutes=1
            )
        # Repeatable read retains the original clock without locking its writer.
        assert session.get_one(ModelClock, 1, populate_existing=True).model_now == now
        return original(session, batch, now)

    monkeypatch.setattr(batches, "details", read_card)
    assert client.get(f"/api/v1/batches/{batch_id}").status_code == 200


def test_interval_cannot_start_before_model_computation_date():
    from backend.app.schemas.predictions import PredictionOut

    raw = prediction(1, START)
    raw.update(
        validity="in_domain",
        ready_date_interval={
            "lower": (START.date() - timedelta(days=1)).isoformat(),
            "upper": (START.date() + timedelta(days=7)).isoformat(),
            "confidence": 0.9,
            "method": "split_conformal_max_residual_per_batch",
            "scope": "simultaneous_ages_7_42",
        },
    )
    with pytest.raises(ValueError, match="Интервал"):
        PredictionOut.model_validate(raw)


def test_daily_features_exclude_anomalies_and_use_known_mass(client, db_sessions):
    batch_id = history(db_sessions)
    with db_sessions.begin() as session:
        batch = session.get_one(Batch, batch_id)
        session.add(MassCheck(batch_id=batch_id, measured_at=START + timedelta(days=1), mass=9.8))
        session.add(
            MassCheck(batch_id=batch_id, measured_at=START + timedelta(days=2, hours=1), mass=9.5)
        )
        session.add(
            Alert(
                camera_id=2,
                parameter="temperature",
                level="critical",
                status="closed",
                started_at=START,
                ended_at=START + timedelta(hours=2),
            )
        )
        session.flush()
        complete, _ = aggregate_daily_features(session, batch, START + timedelta(days=2, hours=2))
        assert complete
        rows = list(session.scalars(select(BatchDailyFeature).order_by(BatchDailyFeature.date)))
        assert len(rows) == 2
        assert rows[0].observed_minutes == 1439
        assert rows[0].expected_minutes == 1440
        assert rows[0].hours_out_temp == pytest.approx(59 / 60)
        assert rows[0].hours_out_rh == pytest.approx(119 / 60)
        assert rows[0].hours_hot == pytest.approx(59 / 60)
        assert rows[0].hours_wet == pytest.approx(119 / 60)
        assert rows[0].degree_hours_hot == pytest.approx(59 / 60)
        assert rows[0].rh_point_hours_wet == pytest.approx(119 / 60)
        assert rows[0].hours_cold == rows[0].hours_dry == 0
        assert rows[0].crit_alerts == 1
        assert rows[0].mass_loss_pct == pytest.approx(2)
        assert rows[1].mass_loss_pct == pytest.approx(
            2
        )  # Future measurement must not leak backward.


def test_missing_history_never_becomes_normal_conditions(client, db_sessions):
    batch_id = history(db_sessions, missing_day=0)

    def forbidden(_):
        pytest.fail("ML must not be called for incomplete history")

    refresh_due_batches(db_sessions, predictor=forbidden)
    with db_sessions() as session:
        assert session.get_one(PredictionState, batch_id).status == "waiting_data"
        assert session.scalar(select(func.count()).select_from(Prediction)) == 0
    card = client.get(f"/api/v1/batches/{batch_id}").json()
    assert card["prediction"] is None
    assert card["prediction_status"] == "waiting_data"


def test_directional_doses_deduplicate_minutes_and_exclude_anomalies(client, db_sessions):
    batch_id = history(db_sessions, days=1)
    with db_sessions.begin() as session:
        session.execute(
            text("""
            UPDATE readings SET temperature=CASE WHEN ts < :hour1 THEN 18
                                                 WHEN ts < :hour2 THEN 12 ELSE 14 END,
                                humidity=CASE WHEN ts < :hour1 THEN 94
                                              WHEN ts < :hour2 THEN 86 ELSE 88 END
        """),
            {"hour1": START + timedelta(hours=1), "hour2": START + timedelta(hours=2)},
        )
        session.add(
            Reading(
                camera_id=2,
                ts=START + timedelta(seconds=20),
                temperature=20,
                humidity=97,
                is_anomaly=False,
            )
        )
        session.add(
            Reading(
                camera_id=2,
                ts=START + timedelta(seconds=40),
                temperature=100,
                humidity=100,
                is_anomaly=True,
            )
        )
        session.flush()
        complete, _ = aggregate_daily_features(
            session, session.get_one(Batch, batch_id), START + timedelta(days=1)
        )
        assert complete
        row = session.scalar(select(BatchDailyFeature))
        assert row.observed_minutes == 1439
        assert row.hours_hot == row.hours_wet == pytest.approx(59 / 60)
        assert row.hours_cold == row.hours_dry == 1
        assert row.degree_hours_hot == pytest.approx((59 * 2 + 2) / 60)
        assert row.rh_point_hours_wet == pytest.approx((59 * 2 + 3) / 60)
        assert row.degree_hours_cold == row.rh_point_hours_dry == 2
        # Reaggregation replaces legacy NULLs and remains idempotent.
        row.hours_hot = None
        session.flush()
        aggregate_daily_features(
            session, session.get_one(Batch, batch_id), START + timedelta(days=1)
        )
        session.expire_all()
        assert session.scalar(select(BatchDailyFeature)).hours_hot == pytest.approx(59 / 60)


def test_refresh_is_daily_and_preserves_last_good_forecast(client, db_sessions):
    batch_id = history(db_sessions)
    now = START + timedelta(days=2, hours=2)
    calls = []

    def predictor(key):
        calls.append(key)
        return prediction(key, now), "test-model"

    refresh_due_batches(db_sessions, predictor=predictor)
    refresh_due_batches(db_sessions, predictor=predictor)
    assert calls == [batch_id]
    card = client.get(f"/api/v1/batches/{batch_id}").json()
    assert card["prediction_status"] == "ready"
    assert card["prediction"]["model_version"] == "test-model"
    assert card["prediction"]["validity"] == "unknown"
    assert card["prediction"]["ready_date_interval"] is None
    assert card["prediction"]["days_left"] == 5
    with db_sessions.begin() as session:
        session.get_one(ModelClock, 1).model_now = now + timedelta(days=1)
        session.bulk_insert_mappings(
            Reading,
            [
                dict(
                    camera_id=2,
                    ts=START + timedelta(days=2, minutes=i),
                    temperature=15,
                    humidity=90,
                    is_anomaly=False,
                )
                for i in range(1440)
            ],
        )

    def offline(_):
        raise httpx.ConnectError("offline")

    refresh_due_batches(db_sessions, predictor=offline)
    card = client.get(f"/api/v1/batches/{batch_id}").json()
    assert card["prediction_status"] == "error"
    assert card["prediction"]["model_version"] == "test-model"
    assert card["prediction"]["days_left"] == 4
    with db_sessions() as session:
        assert session.scalar(select(func.count()).select_from(Prediction)) == 1


@pytest.mark.parametrize("corruption", ["batch_id", "computed_at", "probabilities", "days_left"])
def test_bad_ml_reply_is_not_saved(client, db_sessions, corruption):
    batch_id = history(db_sessions)
    now = START + timedelta(days=2, hours=2)
    bad = prediction(batch_id, now)
    if corruption == "batch_id":
        bad[corruption] = batch_id + 100
    elif corruption == "computed_at":
        bad[corruption] = (now + timedelta(days=1)).isoformat()
    elif corruption == "probabilities":
        bad[corruption] = {"low": 0.9, "medium": 0.9, "high": 0.9}
    else:
        bad[corruption] = 100
    refresh_due_batches(db_sessions, predictor=lambda _: (bad, "bad-model"))
    with db_sessions() as session:
        assert session.get_one(PredictionState, batch_id).status == "error"
        assert session.scalar(select(func.count()).select_from(Prediction)) == 0


def test_retry_backoff_and_recovery(client, db_sessions):
    batch_id = history(db_sessions)
    wall = datetime(2026, 12, 10, tzinfo=UTC)
    calls = []

    def offline(key):
        calls.append(key)
        raise httpx.ConnectError("offline")

    refresh_due_batches(db_sessions, predictor=offline, wall_now=wall)
    refresh_due_batches(db_sessions, predictor=offline, wall_now=wall + timedelta(seconds=1))
    assert calls == [batch_id]
    refresh_due_batches(
        db_sessions,
        predictor=lambda key: (prediction(key, START + timedelta(days=2, hours=2)), "recovered"),
        wall_now=wall + timedelta(seconds=6),
    )
    assert client.get(f"/api/v1/batches/{batch_id}").json()["prediction_status"] == "ready"


def test_mass_check_validation_and_future_cutoff(client, db_sessions):
    batch_id = history(db_sessions)
    response = client.post(
        f"/api/v1/batches/{batch_id}/mass-checks",
        json={"measured_at": (START + timedelta(days=1)).isoformat(), "mass": 9.7},
    )
    assert response.status_code == 201
    assert (
        client.post(
            f"/api/v1/batches/{batch_id}/mass-checks",
            json={"measured_at": (START + timedelta(days=3)).isoformat(), "mass": 9},
        ).status_code
        == 400
    )
    assert (
        client.post(
            f"/api/v1/batches/{batch_id}/mass-checks",
            json={"measured_at": START.isoformat(), "mass": 11},
        ).status_code
        == 400
    )


def test_regime_change_and_camera_move_are_historical(client, db_sessions):
    batch_id = history(db_sessions, days=1)
    with db_sessions.begin() as session:
        session.add(
            Regime(
                camera_id=2,
                valid_from=START + timedelta(hours=12),
                temp_min=16,
                temp_max=18,
                rh_min=88,
                rh_max=92,
            )
        )
        session.add(
            BatchMovement(batch_id=batch_id, camera_id=3, moved_at=START + timedelta(hours=18))
        )
        session.bulk_insert_mappings(
            Reading,
            [
                dict(
                    camera_id=3,
                    ts=START + timedelta(hours=18, minutes=i),
                    temperature=13,
                    humidity=82,
                    is_anomaly=False,
                )
                for i in range(360)
            ],
        )
        session.flush()
        complete, _ = aggregate_daily_features(
            session, session.get_one(Batch, batch_id), START + timedelta(days=1)
        )
        assert complete
        row = session.scalar(select(BatchDailyFeature))
        assert row.hours_out_temp == pytest.approx(6 + 59 / 60)
        assert row.hours_hot == pytest.approx(59 / 60)
        assert row.hours_cold == pytest.approx(6)
        assert row.degree_hours_cold == pytest.approx(6)
        assert row.hours_dry == 0  # Camera 3 has a different humidity regime.
        assert row.observed_minutes == 1439


@pytest.mark.parametrize("schema", [1, 3])
def test_real_ml_reads_sql_and_backend_saves_response(client, db_sessions, tmp_path, schema):
    pytest.importorskip("lightgbm")
    from fastapi.testclient import TestClient

    from emulator.generator import generate_batches
    from ml.advanced import train_advanced
    from ml.serve.app import create_app
    from ml.serve.repository import SqlRepository
    from ml.train import train

    batch_id = history(db_sessions)
    source = tmp_path / "training.csv"
    generate_batches(
        120 if schema == 3 else 30, seed=17, profile="directional" if schema == 3 else "simple"
    ).to_csv(source, index=False)
    model_dir = (
        train_advanced(
            source, tmp_path / "model", seed=17, n_estimators=10, members=2, feature_schema=3
        )
        if schema == 3
        else train(source, tmp_path / "model", seed=17, n_estimators=10)
    )
    repository = SqlRepository("postgresql+psycopg://", engine=db_sessions.kw["bind"])
    with TestClient(create_app(model_dir, repository)) as ml_client:

        def predict_from_service(key):
            response = ml_client.post("/predict", json={"batch_ids": [key]})
            assert response.status_code == 200, response.text
            data = response.json()
            return data["predictions"][0], data["model_version"]

        refresh_due_batches(db_sessions, predictor=predict_from_service)
        card = client.get(f"/api/v1/batches/{batch_id}").json()
        assert card["prediction_status"] == "ready", card
        assert card["prediction"]["model_version"] != "unknown"
        assert len(card["prediction"]["top_factors"]) == 3
        assert card["prediction"]["computed_at"].startswith("2026-11-03T02:00:00")
        if schema == 3:
            with db_sessions.begin() as session:
                row = session.get_one(
                    BatchDailyFeature, (batch_id, START.date() + timedelta(days=1))
                )
                row.hours_hot = None
            assert ml_client.post("/predict", json={"batch_ids": [batch_id]}).status_code == 409
        with db_sessions.begin() as session:
            session.get_one(
                BatchDailyFeature, (batch_id, START.date() + timedelta(days=1))
            ).observed_minutes = 0
        assert ml_client.post("/predict", json={"batch_ids": [batch_id]}).status_code == 409


def test_competing_worker_does_not_duplicate_prediction(client, db_sessions):
    history(db_sessions)
    with db_sessions.kw["bind"].connect() as connection:
        connection.execute(
            text("SELECT pg_advisory_lock(hashtext(current_schema()), :key)"), {"key": LOCK_KEY}
        )
        connection.commit()
        try:

            def forbidden(_):
                pytest.fail("A competing worker must skip a locked refresh")

            refresh_due_batches(db_sessions, predictor=forbidden)
        finally:
            connection.execute(
                text("SELECT pg_advisory_unlock(hashtext(current_schema()), :key)"),
                {"key": LOCK_KEY},
            )
            connection.commit()
