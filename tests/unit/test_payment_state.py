"""Payment life cycle (FR-11): only the allowed transitions, no others."""

import pytest

from app.modules.payment_processing.state import InvalidTransition, state_for


def test_initiated_can_move_to_funds_held():
    state = state_for("Initiated")

    next_state = state.transition_to("FundsHeld")

    assert next_state.name == "FundsHeld"


def test_initiated_cannot_jump_to_completed():
    state = state_for("Initiated")

    with pytest.raises(InvalidTransition):
        state.transition_to("Completed")