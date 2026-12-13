"""Fraud Checks models.

Importing this package registers the table on the shared Base.metadata.
"""

from app.modules.fraud_checks.models.fraud_rule import FraudRule

__all__ = [
    "FraudRule",
]
