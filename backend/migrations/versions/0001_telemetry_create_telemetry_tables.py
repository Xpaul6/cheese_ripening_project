"""Create and seed telemetry tables.

Revision ID: 0001_telemetry
Revises:
"""

from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision = "0001_telemetry"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    cameras = op.create_table(
        "cameras",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("period_no", sa.Integer(), nullable=False),
        sa.Column("active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "model_clock",
        sa.Column("id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("model_now", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "alerts",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("camera_id", sa.Integer(), nullable=False),
        sa.Column("parameter", sa.String(), nullable=False),
        sa.Column("level", sa.String(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("value", sa.Float(), nullable=True),
        sa.Column("violated_bound", sa.String(), nullable=True),
        sa.Column("comment", sa.String(), nullable=True),
        sa.ForeignKeyConstraint(
            ["camera_id"],
            ["cameras.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_alerts_camera_id"), "alerts", ["camera_id"], unique=False)
    op.create_index(
        "uq_alerts_active_camera_parameter",
        "alerts",
        ["camera_id", "parameter"],
        unique=True,
        postgresql_where=sa.text("status <> 'closed'"),
    )
    op.create_table(
        "camera_rule_state",
        sa.Column("camera_id", sa.Integer(), nullable=False),
        sa.Column("last_valid_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("temperature", sa.Float(), nullable=True),
        sa.Column("humidity", sa.Float(), nullable=True),
        sa.Column("temperature_since", sa.DateTime(timezone=True), nullable=True),
        sa.Column("humidity_since", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["camera_id"],
            ["cameras.id"],
        ),
        sa.PrimaryKeyConstraint("camera_id"),
    )
    op.create_table(
        "readings",
        sa.Column("camera_id", sa.Integer(), nullable=False),
        sa.Column("ts", sa.DateTime(timezone=True), nullable=False),
        sa.Column("temperature", sa.Float(), nullable=False),
        sa.Column("humidity", sa.Float(), nullable=False),
        sa.Column("is_anomaly", sa.Boolean(), nullable=False),
        sa.Column("source", sa.String(), server_default="emulator", nullable=False),
        sa.ForeignKeyConstraint(
            ["camera_id"],
            ["cameras.id"],
        ),
        sa.PrimaryKeyConstraint("camera_id", "ts"),
    )
    op.create_index(
        "ix_readings_ts_brin", "readings", ["ts"], unique=False, postgresql_using="brin"
    )
    regimes = op.create_table(
        "regimes",
        sa.Column("camera_id", sa.Integer(), nullable=False),
        sa.Column("valid_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("temp_min", sa.Float(), nullable=False),
        sa.Column("temp_max", sa.Float(), nullable=False),
        sa.Column("rh_min", sa.Float(), nullable=False),
        sa.Column("rh_max", sa.Float(), nullable=False),
        sa.ForeignKeyConstraint(
            ["camera_id"],
            ["cameras.id"],
        ),
        sa.PrimaryKeyConstraint("camera_id", "valid_from"),
    )

    demo_regimes = [
        (1, 8, 12, 88, 92),
        (2, 14, 16, 88, 92),
        (3, 12, 14, 80, 85),
    ]
    op.bulk_insert(
        cameras,
        [
            {"id": camera_id, "name": f"Камера {camera_id}", "period_no": camera_id}
            for camera_id, *_ in demo_regimes
        ],
    )
    op.bulk_insert(
        regimes,
        [
            {
                "camera_id": camera_id,
                "valid_from": datetime(1970, 1, 1, tzinfo=UTC),
                "temp_min": temp_min,
                "temp_max": temp_max,
                "rh_min": rh_min,
                "rh_max": rh_max,
            }
            for camera_id, temp_min, temp_max, rh_min, rh_max in demo_regimes
        ],
    )
    op.execute(
        "SELECT setval(pg_get_serial_sequence('cameras', 'id'), (SELECT MAX(id) FROM cameras))"
    )
    op.execute("INSERT INTO model_clock (id) VALUES (1)")
    op.execute("INSERT INTO camera_rule_state (camera_id) SELECT id FROM cameras")


def downgrade():
    op.drop_table("regimes")
    op.drop_index("ix_readings_ts_brin", table_name="readings", postgresql_using="brin")
    op.drop_table("readings")
    op.drop_table("camera_rule_state")
    op.drop_index(
        "uq_alerts_active_camera_parameter",
        table_name="alerts",
        postgresql_where=sa.text("status <> 'closed'"),
    )
    op.drop_index(op.f("ix_alerts_camera_id"), table_name="alerts")
    op.drop_table("alerts")
    op.drop_table("model_clock")
    op.drop_table("cameras")
