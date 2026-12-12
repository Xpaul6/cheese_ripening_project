from datetime import date, datetime

from sqlalchemy import JSON, Date, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.models.telemetry import TIMESTAMP, Base


class BatchDailyFeature(Base):
    __tablename__ = "batch_daily_features"

    batch_id: Mapped[int] = mapped_column(
        ForeignKey("batches.id", ondelete="CASCADE"), primary_key=True
    )
    date: Mapped[date] = mapped_column(Date, primary_key=True)
    age_days: Mapped[int]
    hours_out_temp: Mapped[float]
    hours_out_rh: Mapped[float]
    hours_hot: Mapped[float | None]
    hours_cold: Mapped[float | None]
    hours_dry: Mapped[float | None]
    hours_wet: Mapped[float | None]
    degree_hours_hot: Mapped[float | None]
    degree_hours_cold: Mapped[float | None]
    rh_point_hours_dry: Mapped[float | None]
    rh_point_hours_wet: Mapped[float | None]
    max_deviation: Mapped[float]
    crit_alerts: Mapped[int]
    mass_loss_pct: Mapped[float]
    observed_minutes: Mapped[int]
    expected_minutes: Mapped[int]


class Prediction(Base):
    __tablename__ = "predictions"

    batch_id: Mapped[int] = mapped_column(
        ForeignKey("batches.id", ondelete="CASCADE"), primary_key=True
    )
    computed_at: Mapped[datetime] = mapped_column(TIMESTAMP, primary_key=True)
    ready_date: Mapped[date] = mapped_column(Date)
    risk_level: Mapped[str]
    probabilities: Mapped[dict] = mapped_column(JSON)
    top_factors: Mapped[list] = mapped_column(JSON)
    model_version: Mapped[str]
    validity: Mapped[str] = mapped_column(default="unknown", server_default="unknown")
    validity_reasons: Mapped[list] = mapped_column(JSON, default=list, server_default="[]")
    ready_date_interval: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class PredictionState(Base):
    __tablename__ = "prediction_state"

    batch_id: Mapped[int] = mapped_column(
        ForeignKey("batches.id", ondelete="CASCADE"), primary_key=True
    )
    feature_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str]
    message: Mapped[str]
    attempted_at: Mapped[datetime | None] = mapped_column(TIMESTAMP)


class MassCheck(Base):
    __tablename__ = "mass_checks"

    batch_id: Mapped[int] = mapped_column(
        ForeignKey("batches.id", ondelete="CASCADE"), primary_key=True
    )
    measured_at: Mapped[datetime] = mapped_column(TIMESTAMP, primary_key=True)
    mass: Mapped[float]
