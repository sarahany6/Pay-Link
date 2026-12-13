"""verification_levels table: basic / verified accounts and their daily limit."""

from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, CheckConstraint, Identity, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.shared.database.base import Base

if TYPE_CHECKING:
    from app.modules.accounts_wallet.models.user import User


class VerificationLevel(Base):
    __tablename__ = "verification_levels"
    __table_args__ = (
        CheckConstraint("daily_limit > 0", name="daily_limit_positive"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    name: Mapped[str] = mapped_column(String(30), unique=True)
    daily_limit: Mapped[Decimal] = mapped_column(Numeric(12, 2))

    users: Mapped[list["User"]] = relationship(back_populates="verification_level")
