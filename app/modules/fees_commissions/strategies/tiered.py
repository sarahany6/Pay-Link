from decimal import Decimal

from app.modules.fees_commissions.strategies.money import to_money


class TieredFee:
    def __init__(self, settings):
        self.threshold = Decimal(settings["threshold"])
        self.low_fee = to_money(settings["low_fee"])
        self.high_fee = to_money(settings["high_fee"])

    def calculate(self, bill_amount):
        if bill_amount <= self.threshold:
            return self.low_fee
        return self.high_fee
