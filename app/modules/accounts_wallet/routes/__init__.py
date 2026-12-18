"""Accounts and Wallet routes: account, wallet, top-up, and refund endpoints.

Public interface for the Accounts and Wallet module routes.
All routers are exposed through this file for easy integration
with the main application.
"""

from app.modules.accounts_wallet.routes.account_routes import router as account_router
from app.modules.accounts_wallet.routes.auth_routes import router as auth_router
from app.modules.accounts_wallet.routes.refund_routes import router as refund_router
from app.modules.accounts_wallet.routes.topup_routes import router as topup_router
from app.modules.accounts_wallet.routes.wallet_routes import router as wallet_router

__all__ = [
    "account_router",
    "auth_router",
    "refund_router",
    "topup_router",
    "wallet_router",
]
