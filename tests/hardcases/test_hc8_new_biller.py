"""Hard case 8: a new biller must be added.

Required outcome: only a new integration and configuration are added; existing
modules are unchanged.
"""

import ast
import inspect
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

import app.modules.biller_integration.factory as factory
from app.config.billers import BILLERS, BillerConfig
from app.modules.biller_integration import (
    BillerAdapter,
    BillerOutcome,
    BillerResult,
    get_adapter,
)

MODULES = Path(inspect.getsourcefile(factory)).resolve().parents[1]
INTERNAL = (
    "app.modules.biller_integration.adapters",
    "app.modules.biller_integration.factory",
)


@dataclass
class NewCoAdapter(BillerAdapter):
    config: BillerConfig

    def inquire(self, account_number):
        return Decimal("10.00")

    def pay(self, payment_reference, account_number, amount):
        return BillerResult(BillerOutcome.SUCCESS, biller_reference="NC-1")

    def query_status(self, payment_reference):
        return BillerResult(BillerOutcome.SUCCESS, biller_reference="NC-1")


def test_hc8_a_new_biller_needs_only_an_adapter_a_registry_line_and_config(monkeypatch):
    """One adapter, one registry line and one config entry add a biller."""
    monkeypatch.setitem(factory._REGISTRY, "newco", NewCoAdapter)
    monkeypatch.setitem(BILLERS, "newco", BillerConfig("http://localhost:9999"))

    adapter = get_adapter("newco")

    assert isinstance(adapter, NewCoAdapter)
    result = adapter.pay("PAY-1", "ACC-1", Decimal("10.00"))
    assert result.outcome == BillerOutcome.SUCCESS
    assert type(get_adapter("electroco")).__name__ == "ElectroCoAdapter"


def test_hc8_no_other_module_reaches_into_the_adapters():
    """Other modules use biller_integration only through its public interface."""
    offenders = []
    for path in MODULES.rglob("*.py"):
        relative = path.relative_to(MODULES)
        if relative.parts[0] == "biller_integration" or "tests" in relative.parts:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and (node.module or "").startswith(INTERNAL):
                offenders.append(str(relative))
    assert offenders == []
