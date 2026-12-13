"""Creates the right adapter for a biller's integration key (Factory pattern).

To add a new biller: write one adapter file, add one line to _REGISTRY,
and add one entry to app/config/billers.py. Nothing else changes.
"""

from app.config.billers import BILLERS
from app.modules.biller_integration.adapters.aquaco import AquaCoAdapter
from app.modules.biller_integration.adapters.base import BillerAdapter
from app.modules.biller_integration.adapters.electroco import ElectroCoAdapter
from app.modules.biller_integration.adapters.topupnet import TopUpNetAdapter

_REGISTRY = {
    "electroco": ElectroCoAdapter,
    "aquaco": AquaCoAdapter,
    "topupnet": TopUpNetAdapter,
}


class UnknownBillerError(Exception):
    pass


def get_adapter(integration_key: str) -> BillerAdapter:
    if integration_key not in _REGISTRY:
        raise UnknownBillerError(integration_key)
    return _REGISTRY[integration_key](BILLERS[integration_key])
