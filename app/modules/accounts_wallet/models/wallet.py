"""wallets table: one EGP wallet per user. Balances are NOT stored here;
they are computed with SUM over ledger_entries."""

from typing import TYPE_CHECKING

from sqlalchemy import (
    CHAR,
    BigInteger,
    CheckConstraint,
    ForeignKey,
    Identity,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.shared.database.base import Base

if TYPE_CHECKING:
    from app.modules.accounts_wallet.models.ledger_entry import LedgerEntry
    from app.modules.accounts_wallet.models.user import User


class Wallet(Base):
    __tablename__ = "wallets"
    __table_args__ = (
        
        CheckConstraint("currency = 'EGP'", name="currency_egp"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id"), unique=True
    )
    currency: Mapped[str] = mapped_column(
        CHAR(3), default="EGP", server_default=text("'EGP'")
    )

    user: Mapped["User"] = relationship(back_populates="wallet")
    ledger_entries: Mapped[list["LedgerEntry"]] = relationship(
        back_populates="wallet"
    )