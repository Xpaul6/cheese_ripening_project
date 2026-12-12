"""Persist model applicability and calibrated readiness bounds."""

import sqlalchemy as sa
from alembic import op

revision = "0007_validity"
down_revision = "0006_ml"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "predictions", sa.Column("validity", sa.String(), nullable=False, server_default="unknown")
    )
    op.add_column(
        "predictions", sa.Column("validity_reasons", sa.JSON(), nullable=False, server_default="[]")
    )
    op.add_column("predictions", sa.Column("ready_date_interval", sa.JSON(), nullable=True))


def downgrade():
    for name in ["ready_date_interval", "validity_reasons", "validity"]:
        op.drop_column("predictions", name)
