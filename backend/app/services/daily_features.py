"""Observed daily increments. Snapshot date D covers readings before D 00:00 UTC."""

from datetime import UTC, datetime, timedelta
from math import ceil

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert

from backend.app.models.predictions import BatchDailyFeature, MassCheck

DAILY_QUERY = text("""
    WITH minutes AS (
        SELECT date_trunc('minute', r.ts) AS minute,
               MAX(CASE WHEN r.temperature < g.temp_min OR r.temperature > g.temp_max
                        THEN 1 ELSE 0 END) AS temp_out,
               MAX(CASE WHEN r.humidity < g.rh_min OR r.humidity > g.rh_max
                        THEN 1 ELSE 0 END) AS rh_out,
               MAX(CASE WHEN r.temperature > g.temp_max THEN 1 ELSE 0 END) AS hours_hot,
               MAX(CASE WHEN r.temperature < g.temp_min THEN 1 ELSE 0 END) AS hours_cold,
               MAX(CASE WHEN r.humidity < g.rh_min THEN 1 ELSE 0 END) AS hours_dry,
               MAX(CASE WHEN r.humidity > g.rh_max THEN 1 ELSE 0 END) AS hours_wet,
               MAX(GREATEST(r.temperature-g.temp_max, 0)) AS degree_hours_hot,
               MAX(GREATEST(g.temp_min-r.temperature, 0)) AS degree_hours_cold,
               MAX(GREATEST(g.rh_min-r.humidity, 0)) AS rh_point_hours_dry,
               MAX(GREATEST(r.humidity-g.rh_max, 0)) AS rh_point_hours_wet,
               MAX(GREATEST(g.temp_min-r.temperature, r.temperature-g.temp_max, 0)) AS deviation
        FROM readings r
        JOIN LATERAL (
            SELECT camera_id FROM batch_movements
            WHERE batch_id=:batch_id AND moved_at <= r.ts
            ORDER BY moved_at DESC LIMIT 1
        ) m ON m.camera_id=r.camera_id
        JOIN LATERAL (
            SELECT temp_min,temp_max,rh_min,rh_max FROM regimes
            WHERE camera_id=r.camera_id AND valid_from <= r.ts
            ORDER BY valid_from DESC LIMIT 1
        ) g ON TRUE
        WHERE r.ts >= :since AND r.ts < :until AND NOT r.is_anomaly
        GROUP BY date_trunc('minute', r.ts)
    )
    SELECT (date_trunc('day',minute AT TIME ZONE 'UTC') + INTERVAL '1 day')::date AS date,
           COUNT(*) AS observed_minutes, SUM(temp_out)/60.0 AS hours_out_temp,
           SUM(hours_hot)/60.0 AS hours_hot,
           SUM(hours_cold)/60.0 AS hours_cold,
           SUM(hours_dry)/60.0 AS hours_dry,
           SUM(hours_wet)/60.0 AS hours_wet,
           SUM(degree_hours_hot)/60.0 AS degree_hours_hot,
           SUM(degree_hours_cold)/60.0 AS degree_hours_cold,
           SUM(rh_point_hours_dry)/60.0 AS rh_point_hours_dry,
           SUM(rh_point_hours_wet)/60.0 AS rh_point_hours_wet,
           SUM(rh_out)/60.0 AS hours_out_rh, MAX(deviation) AS max_deviation
    FROM minutes GROUP BY 1 ORDER BY 1
""")
CRITICAL_QUERY = text("""
    SELECT (date_trunc('day',(a.started_at+INTERVAL '60 minutes') AT TIME ZONE 'UTC')
            +INTERVAL '1 day')::date AS date, COUNT(*) AS count
    FROM alerts a
    JOIN LATERAL (
        SELECT camera_id FROM batch_movements WHERE batch_id=:batch_id
          AND moved_at <= a.started_at+INTERVAL '60 minutes'
        ORDER BY moved_at DESC LIMIT 1
    ) m ON m.camera_id=a.camera_id
    WHERE a.level='critical' AND a.parameter IN ('temperature','humidity')
      AND a.started_at+INTERVAL '60 minutes' >= :since
      AND a.started_at+INTERVAL '60 minutes' < :until
    GROUP BY 1
""")


def aggregate_daily_features(
    session, batch, now: datetime, min_coverage: float = 0.95
) -> tuple[bool, str]:
    started = batch.started_at.astimezone(UTC)
    end = now.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    if end.date() <= started.date():
        return False, "Прогноз появится после первых завершённых модельных суток."
    params = {"batch_id": batch.id, "since": started, "until": end}
    observations = {row["date"]: row for row in session.execute(DAILY_QUERY, params).mappings()}
    critical = dict(session.execute(CRITICAL_QUERY, params).all())
    masses = list(
        session.scalars(
            select(MassCheck)
            .where(MassCheck.batch_id == batch.id, MassCheck.measured_at <= end)
            .order_by(MassCheck.measured_at)
        )
    )
    date = started.date() + timedelta(days=1)
    missing_days = 0
    while date <= end.date():
        boundary = datetime.combine(date, datetime.min.time(), tzinfo=UTC)
        since = max(started, boundary - timedelta(days=1))
        expected = max(1, ceil((boundary - since).total_seconds() / 60))
        row = observations.get(date, {})
        observed = int(row.get("observed_minutes", 0))
        if observed / expected < min_coverage:
            missing_days += 1
        mass = next(
            (item.mass for item in reversed(masses) if item.measured_at <= boundary),
            batch.initial_mass,
        )
        values = dict(
            batch_id=batch.id,
            date=date,
            age_days=(date - started.date()).days,
            hours_out_temp=float(row.get("hours_out_temp", 0)),
            hours_out_rh=float(row.get("hours_out_rh", 0)),
            hours_hot=float(row.get("hours_hot", 0)),
            hours_cold=float(row.get("hours_cold", 0)),
            hours_dry=float(row.get("hours_dry", 0)),
            hours_wet=float(row.get("hours_wet", 0)),
            degree_hours_hot=float(row.get("degree_hours_hot", 0)),
            degree_hours_cold=float(row.get("degree_hours_cold", 0)),
            rh_point_hours_dry=float(row.get("rh_point_hours_dry", 0)),
            rh_point_hours_wet=float(row.get("rh_point_hours_wet", 0)),
            max_deviation=float(row.get("max_deviation", 0)),
            crit_alerts=int(critical.get(date, 0)),
            mass_loss_pct=max(0.0, 100 * (1 - mass / batch.initial_mass)),
            observed_minutes=observed,
            expected_minutes=expected,
        )
        statement = insert(BatchDailyFeature).values(**values)
        session.execute(
            statement.on_conflict_do_update(
                index_elements=[BatchDailyFeature.batch_id, BatchDailyFeature.date],
                set_={
                    key: value for key, value in values.items() if key not in ("batch_id", "date")
                },
            )
        )
        if missing_days:
            return False, (
                f"Не хватает телеметрии за {date}: нужно не менее "
                f"{min_coverage:.0%} пригодных минут каждого дня."
            )
        date += timedelta(days=1)
    if missing_days:
        return False, (
            f"Не хватает телеметрии за {missing_days} сут.: нужно не менее "
            f"{min_coverage:.0%} пригодных минут каждого дня."
        )
    return True, "Суточные признаки готовы."
