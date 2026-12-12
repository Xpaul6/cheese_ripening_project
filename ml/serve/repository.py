"""Feature sources. Production reads PostgreSQL; CSV supports standalone demos."""

import math
import os
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
from sqlalchemy import bindparam, create_engine, text

from ml.features import validate_daily


class IncompleteHistoryError(ValueError):
    pass


class CsvRepository:
    def __init__(self, path: Path, model_now: str | None = None):
        self.path = path
        self.model_now = model_now

    def _snapshot(self) -> tuple[pd.DataFrame, datetime]:
        data = pd.read_csv(self.path)
        dates = pd.to_datetime(data["date"], utc=True)
        now = pd.Timestamp(self.model_now) if self.model_now else dates.max()
        if pd.isna(now) or now.tzinfo is None:
            raise ValueError("Модельное время должно содержать часовой пояс")
        now = now.tz_convert("UTC")
        return data[dates <= now.normalize()], now.to_pydatetime()

    def load(self, batch_ids: list[int]) -> tuple[pd.DataFrame, datetime]:
        data, now = self._snapshot()
        return data[data.batch_id.isin(batch_ids)], now

    def list_batches(self) -> tuple[pd.DataFrame, datetime]:
        data, now = self._snapshot()
        if data.empty:
            return data, now
        data = validate_daily(data)
        return data.groupby("batch_id", sort=False).tail(1), now


class CsvOutcomesRepository:
    """Completed synthetic outcomes for demo evaluation only, never model inputs."""

    def __init__(self, path: Path):
        self.path = path

    def load(self, batch_ids: list[int]) -> dict:
        data = pd.read_csv(
            self.path, usecols=["batch_id", "started_at", "age_days", "ready_age_days"]
        )
        data = data[data.batch_id.isin(batch_ids)]
        outcomes = {}
        for batch_id, batch in data.groupby("batch_id"):
            starts = pd.to_datetime(batch.started_at, errors="raise", utc=True).dt.normalize()
            durations = pd.to_numeric(batch.ready_age_days, errors="raise")
            ages = pd.to_numeric(batch.age_days, errors="raise")
            if (
                starts.isna().any()
                or starts.nunique() != 1
                or durations.nunique() != 1
                or not all(math.isfinite(value) and value > 0 for value in durations)
                or not all(math.isfinite(value) and value > 0 for value in ages)
            ):
                raise ValueError("Некорректные итоговые данные партии")
            ready_age = math.ceil(float(durations.iloc[0]))
            if ages.max() < ready_age:
                continue  # An unfinished batch does not yet have an observed outcome.
            started_at = starts.iloc[0].date()
            outcomes[int(batch_id)] = {
                "started_at": started_at,
                "actual_ready_date": started_at + timedelta(days=ready_age),
            }
        return outcomes


class SqlRepository:
    def __init__(self, url: str, *, engine=None):
        self.engine = engine if engine is not None else create_engine(url, pool_pre_ping=True)
        if self.engine.dialect.name != "postgresql":
            raise ValueError("ML_DATABASE_URL должен указывать на PostgreSQL")

    def load(self, batch_ids: list[int]) -> tuple[pd.DataFrame, datetime]:
        # A consistent, read-only snapshot of both model clock and daily history.
        with self.engine.connect().execution_options(isolation_level="REPEATABLE READ") as conn:
            with conn.begin():
                conn.execute(text("SET TRANSACTION READ ONLY"))
                now = conn.execute(text("SELECT model_now FROM model_clock WHERE id = 1")).scalar()
                if now is None:
                    raise ValueError("Модельные часы ещё не инициализированы")
                now = pd.Timestamp(now).tz_convert("UTC").to_pydatetime()
                query = text("""
                    SELECT f.batch_id, f.date, f.age_days, f.hours_out_temp,
                           f.hours_out_rh, f.max_deviation, f.crit_alerts, f.mass_loss_pct,
                           f.hours_hot, f.hours_cold, f.hours_dry, f.hours_wet, f.degree_hours_hot, f.degree_hours_cold, f.rh_point_hours_dry, f.rh_point_hours_wet,
                           f.observed_minutes, f.expected_minutes,
                           b.started_at, b.initial_mass, b.milk_fat, b.milk_protein,
                           b.milk_acidity, c.period_no
                    FROM batch_daily_features f
                    JOIN batches b ON b.id = f.batch_id
                    LEFT JOIN LATERAL (
                        SELECT m.camera_id FROM batch_movements m
                        WHERE m.batch_id = b.id
                          AND m.moved_at <= (CAST(f.date AS timestamp) AT TIME ZONE 'UTC')
                        ORDER BY m.moved_at DESC LIMIT 1
                    ) movement ON TRUE
                    LEFT JOIN cameras c ON c.id = movement.camera_id
                    WHERE f.batch_id IN :batch_ids AND f.date <= :as_of
                    ORDER BY f.batch_id, f.date
                """).bindparams(bindparam("batch_ids", expanding=True))
                data = pd.read_sql_query(
                    query,
                    conn,
                    params={
                        "batch_ids": batch_ids,
                        "as_of": now.date(),
                    },
                )
                if (
                    not data.empty
                    and (
                        (data.expected_minutes <= 0)
                        | (
                            data.observed_minutes / data.expected_minutes
                            < float(os.getenv("ML_MIN_COVERAGE", "0.95"))
                        )
                    ).any()
                ):
                    raise IncompleteHistoryError("Недостаточно пригодной телеметрии для прогноза")
        return data, now

    def close(self):
        self.engine.dispose()
