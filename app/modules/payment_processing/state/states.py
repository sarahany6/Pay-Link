from app.modules.payment_processing.state.base import PaymentState


class Initiated(PaymentState):
    __slots__ = ()
    name = "Initiated"

    def allowed_next(self):
        return (FundsHeld, Rejected)


class FundsHeld(PaymentState):
    __slots__ = ()
    name = "FundsHeld"

    def allowed_next(self):
        return (SentToBiller,)


class SentToBiller(PaymentState):
    __slots__ = ()
    name = "SentToBiller"

    def allowed_next(self):
        return (Completed, Failed, Unknown)


class Unknown(PaymentState):
    __slots__ = ()
    name = "Unknown"

    def allowed_next(self):
        return (Completed, Failed)


class Failed(PaymentState):
    __slots__ = ()
    name = "Failed"

    def allowed_next(self):
        return (Refunded,)


class Completed(PaymentState):
    __slots__ = ()
    name = "Completed"

    def allowed_next(self):
        return ()


class Rejected(PaymentState):
    __slots__ = ()
    name = "Rejected"

    def allowed_next(self):
        return ()


class Refunded(PaymentState):
    __slots__ = ()
    name = "Refunded"

    def allowed_next(self):
        return ()


_STATES_BY_NAME = {
    state_class.name: state_class
    for state_class in (
        Initiated,
        FundsHeld,
        SentToBiller,
        Unknown,
        Failed,
        Completed,
        Rejected,
        Refunded,
    )
}


def state_for(name: str) -> PaymentState:
    """Return a new state object for the given state name."""
    state_class = _STATES_BY_NAME.get(name)
    if state_class is None:
        raise ValueError(f"Unknown payment state: {name!r}")
    return state_class()
