"""Idempotent find-or-create (FR-10, US-10, US-29)."""

from app.modules.payment_processing.idempotency import DuplicateKey, find_or_create_payment


class FakeRepository:
    """In-memory stand-in for the database, with a unique (customer, key) rule."""

    def __init__(self):
        self.items = {}

    def get_by_key(self, customer_id, key):
        return self.items.get((customer_id, key))

    def add(self, customer_id, key, payment):
        if (customer_id, key) in self.items:
            raise DuplicateKey()
        self.items[(customer_id, key)] = payment
        return payment


class RacingRepository(FakeRepository):
    """Simulates two requests: our lookup misses, but the other request wins the insert."""

    def __init__(self, winner):
        super().__init__()
        self.winner = winner
        self.lookups = 0

    def get_by_key(self, customer_id, key):
        self.lookups += 1
        if self.lookups == 1:
            return None
        return self.winner

    def add(self, customer_id, key, payment):
        raise DuplicateKey()


def test_first_request_creates_a_payment():
    repo = FakeRepository()

    payment, created = find_or_create_payment(repo, 1, "K1", lambda: {"ref": "P1"})

    assert created is True
    assert payment == {"ref": "P1"}


def test_same_key_returns_first_payment_and_creates_nothing_new():
    repo = FakeRepository()
    first, _ = find_or_create_payment(repo, 1, "K1", lambda: {"ref": "P1"})

    second, created = find_or_create_payment(repo, 1, "K1", lambda: {"ref": "P2"})

    assert created is False
    assert second is first
    assert len(repo.items) == 1


def test_same_key_for_different_customers_creates_two_payments():
    repo = FakeRepository()

    find_or_create_payment(repo, 1, "K1", lambda: {"ref": "P1"})
    _, created = find_or_create_payment(repo, 2, "K1", lambda: {"ref": "P2"})

    assert created is True
    assert len(repo.items) == 2


def test_different_keys_create_two_payments():
    repo = FakeRepository()

    find_or_create_payment(repo, 1, "K1", lambda: {"ref": "P1"})
    _, created = find_or_create_payment(repo, 1, "K2", lambda: {"ref": "P2"})

    assert created is True
    assert len(repo.items) == 2


def test_lost_race_returns_the_winning_payment():
    winner = {"ref": "WINNER"}
    repo = RacingRepository(winner)

    payment, created = find_or_create_payment(repo, 1, "K1", lambda: {"ref": "LOSER"})

    assert created is False
    assert payment is winner
