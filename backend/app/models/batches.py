from datetime import datetime

from sqlalchemy import ForeignKey, Index
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.models.telemetry import TIMESTAMP, Base


class Batch(Base):
    __tablename__ = "batches"
    __table_args__ = (Index("ix_batches_camera_status", "current_camera_id", "status"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(unique=True)
    cheese_type: Mapped[str]
    started_at: Mapped[datetime] = mapped_column(TIMESTAMP)
    initial_mass: Mapped[float]
    milk_fat: Mapped[float]
    milk_protein: Mapped[float]
    milk_acidity: Mapped[float]
    current_camera_id: Mapped[int] = mapped_column(ForeignKey("cameras.id"))
    status: Mapped[str] = mapped_column(server_default="active")


class BatchMovement(Base):
    __tablename__ = "batch_movements"

    batch_id: Mapped[int] = mapped_column(
        ForeignKey("batches.id", ondelete="CASCADE"), primary_key=True
    )
    moved_at: Mapped[datetime] = mapped_column(TIMESTAMP, primary_key=True)
    camera_id: Mapped[int] = mapped_column(ForeignKey("cameras.id"))
