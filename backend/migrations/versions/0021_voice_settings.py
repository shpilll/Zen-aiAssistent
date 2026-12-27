"""Store non-secret owner voice preferences separately from automation."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "0021_voice_settings"
down_revision = "0020_scheduled_plan_proposals"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "voice_settings",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("config", postgresql.JSONB(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.CheckConstraint("id = 1", name="voice_settings_singleton"),
        sa.CheckConstraint("version >= 1", name="voice_settings_version"),
    )


def downgrade():
    raise RuntimeError("To roll back voice settings, restore a verified pre-upgrade backup.")
