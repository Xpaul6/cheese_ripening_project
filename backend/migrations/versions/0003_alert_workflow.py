"""Persist operator workflow independently of the telemetry incident."""

import sqlalchemy as sa
from alembic import op

revision = "0003_alert_workflow"
down_revision = "0002_control"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("alerts", sa.Column("acked_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("alerts", sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True))
    op.create_table(
        "alert_comments",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "alert_id",
            sa.Integer(),
            sa.ForeignKey("alerts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("text", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_alert_comments_alert_id", "alert_comments", ["alert_id"])
    op.execute(
        "INSERT INTO alert_comments (alert_id, text) "
        "SELECT id, comment FROM alerts WHERE comment IS NOT NULL ORDER BY id"
    )
    op.drop_index("uq_alerts_active_camera_parameter", table_name="alerts")
    op.create_index(
        "uq_alerts_active_camera_parameter",
        "alerts",
        ["camera_id", "parameter"],
        unique=True,
        postgresql_where=sa.text("ended_at IS NULL"),
    )


def downgrade():
    op.drop_index("uq_alerts_active_camera_parameter", table_name="alerts")
    op.execute("UPDATE alerts SET status = 'closed' WHERE ended_at IS NOT NULL")
    op.execute(
        "UPDATE alerts SET status = CASE WHEN acked_at IS NULL THEN 'new' ELSE 'acked' END "
        "WHERE ended_at IS NULL AND status = 'closed'"
    )
    op.create_index(
        "uq_alerts_active_camera_parameter",
        "alerts",
        ["camera_id", "parameter"],
        unique=True,
        postgresql_where=sa.text("status <> 'closed'"),
    )
    op.drop_table("alert_comments")
    op.drop_column("alerts", "closed_at")
    op.drop_column("alerts", "acked_at")
