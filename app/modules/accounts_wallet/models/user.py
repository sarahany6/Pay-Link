"""users table: customers, agents, admins and support employees."""

from datetime import datetime
from typing import TYPE_CHECKING, Optional

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    String,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.shared.database.base import Base

if TYPE_CHECKING:
    from app.modules.accounts_wallet.models.verification_level import (
        VerificationLevel,
    )
    from app.modules.accounts_wallet.models.wallet import Wallet


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(
            "role IN ('Customer','Agent','Admin','SupportEmployee')",
            name="role_valid",
        ),
        CheckConstraint("status IN ('Active','Blocked')", name="status_valid"),
        CheckConstraint(
            "status='Blocked' OR (blocked_until IS NULL AND block_reason IS NULL "
            "AND velocity_blocked_until IS NULL AND velocity_block_reason IS NULL)",
            name="block_fields_only_if_blocked",
        ),
        CheckConstraint(
            "(role='Customer') = (verification_level_id IS NOT NULL)",
            name="level_iff_customer",
        ),
        CheckConstraint(
            "(role='Agent') = (shop_name IS NOT NULL AND terminal_id IS NOT NULL)",
            name="agent_has_shop_and_terminal",
        ),
        CheckConstraint(
            "role='Agent' OR (shop_name IS NULL AND terminal_id IS NULL)",
            name="shop_fields_only_for_agent",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    role: Mapped[str] = mapped_column(String(20))
    full_name: Mapped[str] = mapped_column(String(100))
    phone_number: Mapped[str] = mapped_column(String(20), unique=True)
    email: Mapped[str] = mapped_column(String(150), unique=True)
    # Hashed password used for user authentication.
    # The original password must never be stored.
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(
        String(10), default="Active", server_default=text("'Active'")
    )
    blocked_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    block_reason: Mapped[str | None] = mapped_column(String(255))
    velocity_blocked_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    velocity_block_reason: Mapped[str | None] = mapped_column(String(255))
    verification_level_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("verification_levels.id")
    )
    shop_name: Mapped[str | None] = mapped_column(String(100))
    terminal_id: Mapped[str | None] = mapped_column(String(30), unique=True)

    verification_level: Mapped[Optional["VerificationLevel"]] = relationship(
        back_populates="users"
    )
    wallet: Mapped[Optional["Wallet"]] = relationship(
        back_populates="user", uselist=False
    )
