
from fastapi import FastAPI

from app.modules.accounts_wallet.routes.account_routes import router as account_router
from app.modules.accounts_wallet.routes.refund_routes import router as refund_router
from app.modules.accounts_wallet.routes.topup_routes import router as topup_router
from app.modules.accounts_wallet.routes.wallet_routes import router as wallet_router
from app.modules.biller_catalog.routes.catalog_routes import router as catalog_router
from app.modules.biller_integration.callbacks import router as biller_callback_router
from app.modules.payment_processing import register_payment_callbacks
from app.modules.payment_processing.routes.dependencies import get_on_outcome
from app.modules.payment_processing.routes.payment_routes import router as payment_router
from app.modules.reconciliation.routes.reconciliation_routes import (
    router as reconciliation_router,
)
from app.modules.support.routes.account_management_routes import (
    router as support_account_router,
)
from app.modules.support.routes.payment_support_routes import (
    router as support_payment_router,
)
from app.shared.database import SessionLocal

app = FastAPI(
    title="Pay-Link API",
    description="Digital Wallet and Bill Payment Platform",
    version="1.0.0",
)


# Health Check
@app.get("/health", tags=["Health"])
def health():
    return {"status": "ok"}


# Accounts Wallet Routes
app.include_router(account_router)
app.include_router(wallet_router)
app.include_router(topup_router)
app.include_router(refund_router)
app.include_router(biller_callback_router)
app.include_router(support_account_router)
app.include_router(support_payment_router)
app.include_router(payment_router)
app.include_router(catalog_router)
app.include_router(reconciliation_router)

# TopUpNet callbacks complete or fail the payment through Payment Processing and
# notify the customer with the same on_outcome as the pay route.
register_payment_callbacks(session_factory=SessionLocal, on_outcome=get_on_outcome())
