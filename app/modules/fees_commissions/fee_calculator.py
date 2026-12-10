from decimal import Decimal

from app.modules.fees_commissions.strategies.fixed import FixedFee
from app.modules.fees_commissions.strategies.percentage import PercentageFee
from app.modules.fees_commissions.strategies.tiered import TieredFee

STRATEGY_TYPES = {
    "fixed": FixedFee,
    "percentage": PercentageFee,
    "tiered": TieredFee,
}


class FeeCalculator:
    def __init__(self, config):
        self.strategies = {}
        for service_type, settings in config["fees"].items():
            fee_type = settings["type"]
            if fee_type not in STRATEGY_TYPES:
                raise ValueError(
                    f"Unknown fee type '{fee_type}' for service '{service_type}'"
                )
            self.strategies[service_type] = STRATEGY_TYPES[fee_type](settings)
        self.promotion = config.get("promotion")

    def calculate(self, service_type, amount, biller_key, today):
        if service_type not in self.strategies:
            raise ValueError(f"Unknown service type: {service_type}")
        if self._promotion_applies(biller_key, today):
            return Decimal("0.00")
        return self.strategies[service_type].calculate(amount)

    def _promotion_applies(self, biller_key, today):
        promo = self.promotion
        if not promo:
            return False
        if biller_key != promo["biller"]:
            return False
        return promo["start"] <= today <= promo["end"]
