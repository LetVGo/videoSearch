from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager

from sqlalchemy.orm import Session

from videosearch.core.database import create_session


def get_db() -> Generator[Session, None, None]:
    """FastAPI request-scoped SQLAlchemy Session dependency (`db: Session = Depends(get_db)`)."""
    db = create_session()
    try:
        yield db
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


@contextmanager
def session_scope(db_url: str | None = None) -> Generator[Session, None, None]:
    """Standalone session context manager ONLY for CLI commands and background worker threads."""
    db = create_session(db_url)
    try:
        yield db
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
