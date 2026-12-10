class DuplicateKey(Exception):
    """Raised by the repository when (customer, key) already exists."""


def find_or_create_payment(repo, customer_id, key, factory):
    """Return (payment, created). Same key gives the first payment."""
    existing = repo.get_by_key(customer_id, key)
    if existing is not None:
        return existing, False

    try:
        return repo.add(customer_id, key, factory()), True
    except DuplicateKey:
        # Another request won the race. Return its payment.
        return repo.get_by_key(customer_id, key), False
