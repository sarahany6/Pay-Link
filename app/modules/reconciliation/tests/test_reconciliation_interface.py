"""The package interface of Reconciliation, and the module rule.

Other modules (and the later nightly job and API routes) must reach the
service functions through app/modules/reconciliation/__init__.py. In the
other direction, reconciliation code may use another module only through
that module's package (`from app.modules.payment_processing import ...`),
never its models, repository or services sub-packages.

One exception, in ALLOWED_FOREIGN_IMPORTS: app.modules.accounts_wallet.services
is Accounts and Wallet's public service interface (its __init__.py says so;
the pay flow and the admin catalog routes use it too). The reconciliation
routes take record_audit from it.
"""

import ast
from pathlib import Path

import app.modules.reconciliation as reconciliation

PACKAGE = Path(reconciliation.__file__).parent
PUBLIC = [
    "InvalidSettlementFile",
    "ReconciliationError",
    "SettlementFileAlreadyImported",
    "SettlementFileNotFound",
    "SettlementRow",
    "import_settlement_file",
    "parse_settlement_csv",
    "reconcile",
]


def test_the_service_functions_and_errors_are_exported_from_the_package():
    for name in PUBLIC:
        assert name in reconciliation.__all__
        assert getattr(reconciliation, name) is not None


def test_every_error_is_a_reconciliation_error():
    for name in ("InvalidSettlementFile", "SettlementFileAlreadyImported",
                 "SettlementFileNotFound"):
        assert issubclass(getattr(reconciliation, name), reconciliation.ReconciliationError)


ALLOWED_FOREIGN_IMPORTS = {"app.modules.accounts_wallet.services"}


def imported_modules(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            yield node.module
        elif isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)


def test_reconciliation_code_uses_other_modules_only_through_their_package():
    wrong = []
    for path in PACKAGE.rglob("*.py"):
        if "tests" in path.relative_to(PACKAGE).parts:
            continue
        for module in imported_modules(path):
            parts = module.split(".")
            if parts[:2] != ["app", "modules"] or len(parts) < 3:
                continue
            if module in ALLOWED_FOREIGN_IMPORTS:
                continue
            if parts[2] != "reconciliation" and len(parts) > 3:
                wrong.append(f"{path.name}: {module}")

    assert wrong == []
