"""Errors raised by the Reconciliation services.

Callers translate these; the services only raise them. The admin routes
(routes/reconciliation_routes.py) turn them into 422, 409 and 404; the
nightly run (nightly.py) logs them and goes on with the next file.
"""


class ReconciliationError(Exception):
    """Base class of the errors raised by this module's services."""


class InvalidSettlementFile(ReconciliationError, ValueError):
    """The settlement file (or its name) is refused; nothing was stored.

    errors lists every problem found, one string each; parser problems start
    with "line <n>:" (the header is line 1).
    """

    def __init__(self, errors: list[str]) -> None:
        self.errors = list(errors)
        super().__init__("settlement file refused:\n" + "\n".join(self.errors))


class SettlementFileAlreadyImported(ReconciliationError):
    """The biller already sent a file with this name; nothing was stored."""


class SettlementFileNotFound(ReconciliationError):
    """No settlement file exists with the given id."""
