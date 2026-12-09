from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

TIMESTAMP = DateTime(timezone=True)


class Base(DeclarativeBase):
    pass


class Camera(Base):
    __tablename__ = "cameras"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str]
    period_no: Mapped[int]
    active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))


class Regime(Base):
    __tablename__ = "regimes"

    camera_id: Mapped[int] = mapped_column(ForeignKey("cameras.id"), primary_key=True)
    valid_from: Mapped[datetime] = mapped_column(TIMESTAMP, primary_key=True)
    temp_min: Mapped[float]
    temp_max: Mapped[float]
    rh_min: Mapped[float]
    rh_max: Mapped[float]


class Reading(Base):
    __tablename__ = "readings"
    __table_args__ = (Index("ix_readings_ts_brin", "ts", postgresql_using="brin"),)

    camera_id: Mapped[int] = mapped_column(ForeignKey("cameras.id"), primary_key=True)
    ts: Mapped[datetime] = mapped_column(TIMESTAMP, primary_key=True)
    temperature: Mapped[float]
    humidity: Mapped[float]
    is_anomaly: Mapped[bool]
    source: Mapped[str] = mapped_column(String, server_default="emulator")


class ModelClock(Base):
    __tablename__ = "model_clock"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    started_at: Mapped[datetime | None] = mapped_column(TIMESTAMP)
    model_now: Mapped[datetime | None] = mapped_column(TIMESTAMP)
    last_batch_model_now: Mapped[datetime | None] = mapped_column(TIMESTAMP)
    last_batch_received_at: Mapped[datetime | None] = mapped_column(TIMESTAMP)


class CameraRuleState(Base):
    __tablename__ = "camera_rule_state"

    camera_id: Mapped[int] = mapped_column(ForeignKey("cameras.id"), primary_key=True)
    last_valid_at: Mapped[datetime | None] = mapped_column(TIMESTAMP)
    monitoring_since: Mapped[datetime | None] = mapped_column(TIMESTAMP)
    temperature: Mapped[float | None]
    humidity: Mapped[float | None]
    temperature_since: Mapped[datetime | None] = mapped_column(TIMESTAMP)
    humidity_since: Mapped[datetime | None] = mapped_column(TIMESTAMP)


class Alert(Base):
    __tablename__ = "alerts"
    __table_args__ = (
        Index(
            "uq_alerts_active_camera_parameter",
            "camera_id",
            "parameter",
            unique=True,
            postgresql_where=text("ended_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    camera_id: Mapped[int] = mapped_column(ForeignKey("cameras.id"), index=True)
    parameter: Mapped[str]
    level: Mapped[str]
    started_at: Mapped[datetime] = mapped_column(TIMESTAMP)
    ended_at: Mapped[datetime | None] = mapped_column(TIMESTAMP)
    status: Mapped[str]
    value: Mapped[float | None] = mapped_column(Float)
    violated_bound: Mapped[str | None]
    comment: Mapped[str | None]
    acked_at: Mapped[datetime | None] = mapped_column(TIMESTAMP)
    closed_at: Mapped[datetime | None] = mapped_column(TIMESTAMP)
    comments: Mapped[list["AlertComment"]] = relationship(
        order_by="AlertComment.id",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class AlertComment(Base):
    __tablename__ = "alert_comments"

    id: Mapped[int] = mapped_column(primary_key=True)
    alert_id: Mapped[int] = mapped_column(ForeignKey("alerts.id", ondelete="CASCADE"), index=True)
    text: Mapped[str]
    created_at: Mapped[datetime | None] = mapped_column(TIMESTAMP)
