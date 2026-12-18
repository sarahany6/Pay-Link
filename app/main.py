import asyncio
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI

from app.modules.accounts_wallet.routes.account_routes import router as account_router
from app.modules.accounts_wallet.routes.auth_routes import router as auth_router
from app.modules.accounts_wallet.routes.refund_routes import router as refund_router
from app.modules.accounts_wallet.routes.topup_routes import router as topup_router
from app.modules.accounts_wallet.routes.wallet_routes import router as wallet_router
from app.modules.biller_catalog.routes.admin_routes import router as admin_router
from app.modules.biller_catalog.routes.catalog_routes import router as catalog_router
from app.modules.biller_integration import get_adapter
from app.modules.biller_integration.callbacks import router as biller_callback_router
from app.modules.payment_processing import register_payment_callbacks
from app.modules.payment_processing.routes.dependencies import get_on_outcome
from app.modules.payment_processing.routes.payment_routes import (
    router as payment_router,
)
from app.modules.reconciliation.routes.reconciliation_routes import (
    router as reconciliation_router,
)
from app.modules.support.routes.account_management_routes import (
    router as support_account_router,
)
from app.modules.support.routes.payment_support_routes import (
    router as support_payment_router,
)
from app.scheduler import Scheduler, run_forever, scheduler_enabled
from app.shared.database import SessionLocal


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Start the re-query scheduler with the app and stop it at shutdown.

    PAYLINK_SCHEDULER_ENABLED=0 leaves it off (the tests do that, conftest.py).
    """
    task = None
    if scheduler_enabled():
        scheduler = Scheduler(
            SessionLocal, adapter_factory=get_adapter, on_outcome=app.state.on_outcome
        )
        task = asyncio.create_task(run_forever(scheduler))
    yield
    if task is not None:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


app = FastAPI(
    title="Pay-Link API",
    description="Digital Wallet and Bill Payment Platform",
    version="1.0.0",
    lifespan=lifespan,
)


# Health Check
@app.get("/health", tags=["Health"])
def health():
    return {"status": "ok"}


# Accounts Wallet Routes
app.include_router(account_router)
app.include_router(auth_router)
app.include_router(wallet_router)
app.include_router(topup_router)
app.include_router(refund_router)
app.include_router(biller_callback_router)
app.include_router(support_account_router)
app.include_router(support_payment_router)
app.include_router(payment_router)
app.include_router(catalog_router)
app.include_router(reconciliation_router)
app.include_router(admin_router)

# One shared customer notifier (SMS + push). The pay route gets it through its
# own dependency (get_on_outcome is cached, so it is this same object); the
# reconciliation routes and the scheduler read it from app.state, and the
# TopUpNet callbacks get it here.
app.state.on_outcome = get_on_outcome()
register_payment_callbacks(session_factory=SessionLocal, on_outcome=app.state.on_outcome)
