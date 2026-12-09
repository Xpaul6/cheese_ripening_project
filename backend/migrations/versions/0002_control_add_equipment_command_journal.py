"""add equipment command journal

Revision ID: 0002_control
Revises: 0001_telemetry
"""

import sqlalchemy as sa
from alembic import op

revision = "0002_control"
down_revision = "0001_telemetry"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "commands",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("camera_id", sa.Integer(), nullable=False),
        sa.Column("type", sa.String(), nullable=False),
        sa.Column("issued_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("released_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "issued_delivered", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        sa.Column(
            "released_delivered", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["camera_id"],
            ["cameras.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_commands_camera_issued", "commands", ["camera_id", "issued_at"], unique=False
    )
    op.create_index(
        "uq_commands_active_camera_type",
        "commands",
        ["camera_id", "type"],
        unique=True,
        postgresql_where=sa.text("released_at IS NULL"),
    )


def downgrade():
    op.drop_index(
        "uq_commands_active_camera_type",
        table_name="commands",
        postgresql_where=sa.text("released_at IS NULL"),
    )
    op.drop_index("ix_commands_camera_issued", table_name="commands")
    op.drop_table("commands")
