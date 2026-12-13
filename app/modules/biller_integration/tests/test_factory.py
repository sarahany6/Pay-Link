import pytest

from app.modules.biller_integration import get_adapter
from app.modules.biller_integration.adapters.aquaco import AquaCoAdapter
from app.modules.biller_integration.adapters.electroco import ElectroCoAdapter
from app.modules.biller_integration.adapters.topupnet import TopUpNetAdapter
from app.modules.biller_integration.factory import UnknownBillerError


@pytest.mark.parametrize("key, cls", [
    ("electroco", ElectroCoAdapter),
    ("aquaco", AquaCoAdapter),
    ("topupnet", TopUpNetAdapter),
])
def test_factory_returns_right_adapter(key, cls):
    assert isinstance(get_adapter(key), cls)


def test_unknown_key_raises():
    with pytest.raises(UnknownBillerError):
        get_adapter("nope")
