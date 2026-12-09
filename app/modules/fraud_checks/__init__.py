"""Fraud Checks module: configurable fraud rules.

Public interface for now: the models. The rule chain will be added here later
and exposed through this file.
"""

from app.modules.fraud_checks.models import FraudRule

__all__ = [
    "FraudRule",
]
