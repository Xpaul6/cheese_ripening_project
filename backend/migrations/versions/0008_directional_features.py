"""Nullable directional exposures: legacy history remains explicitly unknown."""

import sqlalchemy as sa
from alembic import op

revision = "0008_directions"
down_revision = "0007_validity"
branch_labels = None
depends_on = None

COLUMNS = (
    "hours_hot",
    "hours_cold",
    "hours_dry",
    "hours_wet",
    "degree_hours_hot",
    "degree_hours_cold",
    "rh_point_hours_dry",
    "rh_point_hours_wet",
)


def upgrade():
    for name in COLUMNS:
        op.add_column("batch_daily_features", sa.Column(name, sa.Float(), nullable=True))


def downgrade():
    for name in reversed(COLUMNS):
        op.drop_column("batch_daily_features", name)
