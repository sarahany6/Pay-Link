"""Support module: operations performed by support employees.

For now this covers account management only: blocking and unblocking
Customer and Agent accounts. Payment search and payment state history will be
added later.

Nothing is imported here on purpose: the Support module has no models, and
importing the services or schemas from the package root could create circular
imports. Import them from their own packages:

    from app.modules.support.services import block_account, unblock_account
    from app.modules.support.schemas import BlockAccountRequest
"""
