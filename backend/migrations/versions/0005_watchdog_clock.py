"""Persist the source-clock anchor for telemetry outages."""

import sqlalchemy as sa
from alembic import op

revision = "0005_watchdog_clock"
down_revision = "0004_batches"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "camera_rule_state",
        sa.Column("monitoring_since", sa.DateTime(timezone=True), nullable=True),
    )
    for field in ("last_batch_model_now", "last_batch_received_at"):
        op.add_column("model_clock", sa.Column(field, sa.DateTime(timezone=True), nullable=True))


def downgrade():
    op.drop_column("camera_rule_state", "monitoring_since")
    op.drop_column("model_clock", "last_batch_received_at")
    op.drop_column("model_clock", "last_batch_model_now")
