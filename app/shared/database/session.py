"""Database engine and session factory."""

import os

from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

load_dotenv()

# Read from the environment so no password is ever committed to the repo.
# The default matches the docker compose service and works for local dev.
DATABASE_URL = os.getenv("DATABASE_URL")

# One engine per application: it owns the connection pool.
engine = create_engine(
    DATABASE_URL,
    pool_pre_ping=True,  # drop dead connections instead of failing a request
    # The defaults (5 + 10) are for development. Raise them for load tests.
    pool_size=int(os.getenv("DB_POOL_SIZE", "5")),
    max_overflow=int(os.getenv("DB_MAX_OVERFLOW", "10")),
    future=True,
)

# A factory that creates a new session (one unit of work) on demand.
# - autoflush=False: changes are sent to the DB only when we say so.
# - expire_on_commit=False: objects stay readable after commit.
# Commits are explicit: services decide when a money operation is complete.
SessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    autocommit=False,
    expire_on_commit=False,
)
