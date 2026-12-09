from datetime import datetime

from sqlalchemy import ForeignKey, Index, text
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.models.telemetry import TIMESTAMP, Base


class Command(Base):
    __tablename__ = "commands"
    __table_args__ = (
        Index("ix_commands_camera_issued", "camera_id", "issued_at"),
        Index(
            "uq_commands_active_camera_type",
            "camera_id",
            "type",
            unique=True,
            postgresql_where=text("released_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    camera_id: Mapped[int] = mapped_column(ForeignKey("cameras.id"))
    type: Mapped[str]
    issued_at: Mapped[datetime] = mapped_column(TIMESTAMP)
    released_at: Mapped[datetime | None] = mapped_column(TIMESTAMP)
    issued_delivered: Mapped[bool] = mapped_column(server_default=text("false"))
    released_delivered: Mapped[bool] = mapped_column(server_default=text("false"))
