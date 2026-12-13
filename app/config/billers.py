"""Biller connection settings: URLs come from the environment, the timeout
comes from the business rules (one place for the 10 second rule)."""

import os
from dataclasses import dataclass

from app.config.business_rules import RULES


@dataclass(frozen=True)
class BillerConfig:
    base_url: str
    timeout: float = float(RULES.biller_timeout_seconds)
    secret: str = ""


BILLERS = {
    "electroco": BillerConfig(
        os.getenv("ELECTROCO_URL", "http://localhost:9001"),
        secret=os.getenv("ELECTROCO_SECRET", "")),
    "aquaco": BillerConfig(
        os.getenv("AQUACO_URL", "http://localhost:9002")),
    "topupnet": BillerConfig(
        os.getenv("TOPUPNET_URL", "http://localhost:9003"),
        secret=os.getenv("TOPUPNET_SECRET", "")),
}
