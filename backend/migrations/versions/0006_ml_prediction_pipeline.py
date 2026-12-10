"""Daily ML features, predictions, refresh state and observed batch mass.

Revision ID: 0006_ml
Revises: 0005_watchdog_clock
"""

import sqlalchemy as sa
from alembic import op

revision = "0006_ml"
down_revision = "0005_watchdog_clock"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "batch_daily_features",
        sa.Column(
            "batch_id",
            sa.Integer(),
            sa.ForeignKey("batches.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("date", sa.Date(), primary_key=True),
        sa.Column("age_days", sa.Integer(), nullable=False),
        sa.Column("hours_out_temp", sa.Float(), nullable=False),
        sa.Column("hours_out_rh", sa.Float(), nullable=False),
        sa.Column("max_deviation", sa.Float(), nullable=False),
        sa.Column("crit_alerts", sa.Integer(), nullable=False),
        sa.Column("mass_loss_pct", sa.Float(), nullable=False),
        sa.Column("observed_minutes", sa.Integer(), nullable=False),
        sa.Column("expected_minutes", sa.Integer(), nullable=False),
        sa.CheckConstraint("age_days > 0 AND observed_minutes >= 0 AND expected_minutes > 0"),
        sa.CheckConstraint("hours_out_temp BETWEEN 0 AND 24 AND hours_out_rh BETWEEN 0 AND 24"),
    )
    op.create_table(
        "predictions",
        sa.Column(
            "batch_id",
            sa.Integer(),
            sa.ForeignKey("batches.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("computed_at", sa.DateTime(timezone=True), primary_key=True),
        sa.Column("ready_date", sa.Date(), nullable=False),
        sa.Column("risk_level", sa.String(), nullable=False),
        sa.Column("probabilities", sa.JSON(), nullable=False),
        sa.Column("top_factors", sa.JSON(), nullable=False),
        sa.Column("model_version", sa.String(), nullable=False),
        sa.CheckConstraint("risk_level IN ('low', 'medium', 'high')"),
    )
    op.create_table(
        "prediction_state",
        sa.Column(
            "batch_id",
            sa.Integer(),
            sa.ForeignKey("batches.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("feature_date", sa.Date(), nullable=True),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("message", sa.String(), nullable=False),
        sa.Column("attempted_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_table(
        "mass_checks",
        sa.Column(
            "batch_id",
            sa.Integer(),
            sa.ForeignKey("batches.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("measured_at", sa.DateTime(timezone=True), primary_key=True),
        sa.Column("mass", sa.Float(), nullable=False),
        sa.CheckConstraint("mass > 0"),
    )


def downgrade():
    op.drop_table("mass_checks")
    op.drop_table("prediction_state")
    op.drop_table("predictions")
    op.drop_table("batch_daily_features")
