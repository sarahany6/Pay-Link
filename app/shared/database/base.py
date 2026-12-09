"""SQLAlchemy Declarative Base shared by every PayLink model."""

from sqlalchemy import MetaData
from sqlalchemy.orm import DeclarativeBase

# Fixed names for constraints and indexes. Without this, PostgreSQL invents
# names, and Alembic cannot reliably drop or change CHECK / UNIQUE / FK
# constraints later (the ERD relies on many of them).
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    """Parent class of all models (users, wallets, ledger_entries, ...)."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)
