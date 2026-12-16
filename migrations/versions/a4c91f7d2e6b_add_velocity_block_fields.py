"""add separate Velocity block fields to users

Revision ID: a4c91f7d2e6b
Revises: de8aebc0c0df
Create Date: 2026-12-16

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a4c91f7d2e6b"
down_revision: str | Sequence[str] | None = "de8aebc0c0df"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


_BLOCK_FIELDS_CHECK = "ck_users_block_fields_only_if_blocked"
_LEGACY_BLOCK_FIELDS_EXPRESSION = (
    "status='Blocked' OR (blocked_until IS NULL AND block_reason IS NULL)"
)
_ALL_BLOCK_FIELDS_EXPRESSION = (
    "status='Blocked' OR (blocked_until IS NULL AND block_reason IS NULL "
    "AND velocity_blocked_until IS NULL AND velocity_block_reason IS NULL)"
)


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("velocity_blocked_until", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "users",
        sa.Column("velocity_block_reason", sa.String(length=255), nullable=True),
    )
    op.drop_constraint(op.f(_BLOCK_FIELDS_CHECK), "users", type_="check")
    op.create_check_constraint(
        op.f(_BLOCK_FIELDS_CHECK), "users", _ALL_BLOCK_FIELDS_EXPRESSION
    )


def downgrade() -> None:
    op.drop_constraint(op.f(_BLOCK_FIELDS_CHECK), "users", type_="check")
    op.create_check_constraint(
        op.f(_BLOCK_FIELDS_CHECK), "users", _LEGACY_BLOCK_FIELDS_EXPRESSION
    )
    op.drop_column("users", "velocity_block_reason")
    op.drop_column("users", "velocity_blocked_until")
