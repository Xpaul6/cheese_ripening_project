"""Seed an explicitly synthetic, fully observed 10-day history for the integrated demo."""

import argparse
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from backend.app.database import Session
from backend.app.jobs.predictions import refresh_due_batches
from backend.app.models.batches import Batch, BatchMovement
from backend.app.models.predictions import MassCheck
from backend.app.models.telemetry import Alert, Camera, ModelClock, Reading, Regime

NUMBER = "ДЕМО-ML-01"


def seed(session_factory=Session, *, number=NUMBER) -> int:
    with session_factory.begin() as session:
        existing = session.scalar(select(Batch).where(Batch.number == number))
        if existing:
            return existing.id
        camera = session.get_one(Camera, 2)
        if not camera.active:
            raise ValueError("Для демонстрации включите камеру 2")
        clock = session.get_one(ModelClock, 1, with_for_update=True)
        now = clock.model_now or datetime(2026, 12, 1, 10, tzinfo=UTC)
        end = now.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        start = end - timedelta(days=10)
        batch = Batch(
            number=number,
            cheese_type="Голландский",
            started_at=start,
            current_camera_id=2,
            initial_mass=14,
            milk_fat=3.8,
            milk_protein=3.2,
            milk_acidity=18,
            status="active",
        )
        session.add(batch)
        session.flush()
        session.add(BatchMovement(batch_id=batch.id, camera_id=2, moved_at=start))
        regimes = list(
            session.scalars(
                select(Regime)
                .where(Regime.camera_id == 2, Regime.valid_from < end)
                .order_by(Regime.valid_from.desc())
            )
        )
        pending = []
        for day in range(11):
            since = start + timedelta(days=day)
            minute_count = 1440 if day < 10 else int((now - end).total_seconds() // 60) + 1
            for minute in range(minute_count):
                ts = since + timedelta(minutes=minute)
                regime = next((regime for regime in regimes if regime.valid_from <= ts), None)
                if regime is None:
                    raise ValueError("Нет исторического режима камеры 2")
                pending.append(
                    dict(
                        camera_id=2,
                        ts=ts,
                        temperature=regime.temp_max + 0.8
                        if minute < 120
                        else (regime.temp_min + regime.temp_max) / 2,
                        humidity=min(100, regime.rh_max + 1)
                        if minute < 180
                        else (regime.rh_min + regime.rh_max) / 2,
                        is_anomaly=False,
                        source="synthetic_ml_demo",
                    )
                )
                if len(pending) >= 1000:
                    session.execute(insert(Reading).on_conflict_do_nothing(), pending)
                    pending = []
            if day < 10:
                session.add(
                    MassCheck(
                        batch_id=batch.id,
                        measured_at=since + timedelta(days=1),
                        mass=batch.initial_mass * (1 - 0.0012 * (day + 1)),
                    )
                )
            for parameter, minutes in [("temperature", 120), ("humidity", 180)]:
                if since + timedelta(minutes=minutes) > now:
                    continue
                session.add(
                    Alert(
                        camera_id=2,
                        parameter=parameter,
                        level="critical",
                        status="closed",
                        started_at=since,
                        ended_at=since + timedelta(minutes=minutes),
                        closed_at=since + timedelta(minutes=minutes),
                        comment="Синтетическая история для демонстрации ML",
                    )
                )
        if pending:
            session.execute(insert(Reading).on_conflict_do_nothing(), pending)
        clock.model_now = now
        if clock.started_at is None:
            clock.started_at = start
        batch_id = batch.id
    return batch_id


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--number", default=NUMBER)
    args = parser.parse_args()
    batch_id = seed(number=args.number)
    refresh_due_batches(batch_ids=[batch_id], force=True)
    print(
        f"Партия {args.number}, id={batch_id}: создана синтетическая история 10 суток и запрошен прогноз."
    )


if __name__ == "__main__":
    main()
