"""system_accounts table: PayLink's own accounts (e.g. fee income, commission
payer) used as the other side of ledger entries."""

from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, Identity, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.shared.database.base import Base

if TYPE_CHECKING:
    from app.modules.accounts_wallet.models.ledger_entry import LedgerEntry


class SystemAccount(Base):
    __tablename__ = "system_accounts"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    name: Mapped[str] = mapped_column(String(50), unique=True)

    ledger_entries: Mapped[list["LedgerEntry"]] = relationship(
        back_populates="system_account"
    )
