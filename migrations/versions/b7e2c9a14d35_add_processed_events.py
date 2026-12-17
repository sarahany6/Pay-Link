"""add processed_events for idempotent consumers

Revision ID: b7e2c9a14d35
Revises: a4c91f7d2e6b
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b7e2c9a14d35"
down_revision: str | Sequence[str] | None = "a4c91f7d2e6b"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "processed_events",
        sa.Column("consumer", sa.String(length=50), nullable=False),
        sa.Column("event_id", sa.String(length=36), nullable=False),
        sa.Column("event_type", sa.String(length=50), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("consumer", "event_id", name="pk_processed_events"),
    )


def downgrade() -> None:
    op.drop_table("processed_events")
