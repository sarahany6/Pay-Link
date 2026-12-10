from decimal import Decimal

from app.modules.fees_commissions.strategies.money import to_money


class PercentageFee:
    def __init__(self, settings):
        self.rate = Decimal(settings["rate"])
        self.minimum = to_money(settings["minimum"])

    def calculate(self, bill_amount):
        fee = to_money(bill_amount * self.rate / Decimal("100"))
        return max(fee, self.minimum)
