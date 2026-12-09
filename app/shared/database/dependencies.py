"""FastAPI dependency that gives each request its own database session."""

from collections.abc import Generator

from sqlalchemy.orm import Session

from app.shared.database.session import SessionLocal


def get_db() -> Generator[Session, None, None]:
    """Open a session for one request and always close it afterwards.

    Usage in a router:  db: Session = Depends(get_db)
    If the request fails before commit, the open transaction is rolled back.
    """
    db = SessionLocal()
    try:
        yield db
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
