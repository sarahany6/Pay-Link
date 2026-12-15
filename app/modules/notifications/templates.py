"""Message texts for payment outcomes. Pure logic: no database access."""

from app.modules.notifications.events import PaymentOutcomeEvent


def render_message(event: PaymentOutcomeEvent) -> str:
    """Return the customer message for a Completed, Failed or Unknown payment."""
    if event.outcome == "Completed":
        return f"Payment {event.reference} of {event.amount} EGP was completed."
    if event.outcome == "Failed":
        reason = event.reason or "unknown reason"
        return f"Payment {event.reference} of {event.amount} EGP failed: {reason}."
    if event.outcome == "Unknown":
        return f"Payment {event.reference} of {event.amount} EGP is still processing."
    raise ValueError(f"no message for outcome: {event.outcome}")
