from logging.config import fileConfig
from alembic import context
from app.shared.database.base import Base
from app.shared.database.session import engine
import app.modules.accounts_wallet.models
import app.modules.biller_catalog.models
import app.modules.fees_commissions.models
import app.modules.fraud_checks.models
import app.modules.notifications.models
import app.modules.payment_processing.models
import app.modules.reconciliation.models
import app.shared.events.idempotency

# Import all models so Alembic can detect their tables.
# We will add the model imports after checking the models/__init__.py files.

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=engine.url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
