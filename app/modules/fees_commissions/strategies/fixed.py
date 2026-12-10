from app.modules.fees_commissions.strategies.money import to_money


class FixedFee:
    def __init__(self, settings):
        self.amount = to_money(settings["amount"])

    def calculate(self, bill_amount):
        return self.amount
