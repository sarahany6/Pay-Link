"""Payment life cycle (FR-11): only the allowed transitions, no others."""

import pytest

from app.modules.payment_processing.state import InvalidTransition, state_for

ALL_STATES = [
    "Initiated", "FundsHeld", "SentToBiller", "Completed",
    "Failed", "Unknown", "Rejected", "Refunded",
]
ALLOWED = {
    "Initiated": ["FundsHeld", "Rejected"],
    "FundsHeld": ["SentToBiller"],
    "SentToBiller": ["Completed", "Failed", "Unknown"],
    "Unknown": ["Completed", "Failed"],
    "Failed": ["Refunded"],
}

ALLOWED_PAIRS = [(src, dst) for src, targets in ALLOWED.items() for dst in targets]
FORBIDDEN_PAIRS = [
    (src, dst) for src in ALL_STATES for dst in ALL_STATES
    if (src, dst) not in ALLOWED_PAIRS
]


def test_initiated_can_move_to_funds_held():
    state = state_for("Initiated")

    next_state = state.transition_to("FundsHeld")

    assert next_state.name == "FundsHeld"


def test_initiated_cannot_jump_to_completed():
    state = state_for("Initiated")

    with pytest.raises(InvalidTransition):
        state.transition_to("Completed")


# The 9 allowed transitions
@pytest.mark.parametrize("src, dst", ALLOWED_PAIRS)
def test_allowed_transition_returns_target_state(src, dst):
    assert state_for(src).transition_to(dst).name == dst


# Every other (from, to) pair is refused, including the final states
@pytest.mark.parametrize("src, dst", FORBIDDEN_PAIRS)
def test_forbidden_transition_raises(src, dst):
    with pytest.raises(InvalidTransition):
        state_for(src).transition_to(dst)


# Unknown is never refunded directly
def test_unknown_cannot_go_directly_to_refunded():
    with pytest.raises(InvalidTransition):
        state_for("Unknown").transition_to("Refunded")


# Unknown state name
def test_state_for_unknown_name_raises_value_error():
    with pytest.raises(ValueError):
        state_for("Bogus")


def test_transition_to_unknown_name_raises_invalid_transition():
    with pytest.raises(InvalidTransition):
        state_for("Initiated").transition_to("Bogus")


# States are immutable
@pytest.mark.parametrize("name", ALL_STATES)
def test_state_objects_are_immutable(name):
    state = state_for(name)
    with pytest.raises(AttributeError):
        state.extra = 1
