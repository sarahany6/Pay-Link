"""billers table: companies that issue bills and receive payments."""

from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, Boolean, Identity, String, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.shared.database.base import Base

if TYPE_CHECKING:
    from app.modules.biller_catalog.models.biller_service import BillerService


class Biller(Base):
    __tablename__ = "billers"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    name: Mapped[str] = mapped_column(String(50), unique=True)
    integration_key: Mapped[str] = mapped_column(String(50), unique=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=text("true")
    )

    services: Mapped[list["BillerService"]] = relationship(back_populates="biller")
