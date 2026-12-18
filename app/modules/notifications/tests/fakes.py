"""Fake database sessions for tests that check what an observer saves.

A FakeSessionFactory is given to an observer as its session_factory. Each call
opens a FakeSession that keeps the rows added to it and whether it committed.
No database is needed.
"""


class FakeSession:
    def __init__(self):
        self.added = []
        self.committed = False

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False

    def add(self, row):
        self.added.append(row)

    def flush(self):
        pass

    def commit(self):
        self.committed = True


class FakeSessionFactory:
    def __init__(self):
        self.sessions = []

    def __call__(self):
        session = FakeSession()
        self.sessions.append(session)
        return session

    @property
    def saved(self):
        """Every row of every committed session."""
        return [row for session in self.sessions if session.committed for row in session.added]
