import os
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import create_engine, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import get_settings


class Base(DeclarativeBase):
    pass


_engine = None
_SessionLocal: sessionmaker | None = None
_pid: int | None = None


def engine():
    """Engine for this process. The RQ worker forks a child per job, and a
    connection pool must never be shared across a fork, so a new process gets
    its own engine."""
    global _engine, _SessionLocal, _pid
    if _engine is not None and _pid != os.getpid():
        _engine.dispose(close=False)
        _engine = None
    if _engine is None:
        _pid = os.getpid()
        _engine = create_engine(get_settings().database_url, pool_pre_ping=True, future=True)
        _SessionLocal = sessionmaker(bind=_engine, expire_on_commit=False)
    return _engine


def init_db() -> None:
    """Create the PostGIS extension and tables. Safe to run on every start."""
    from . import models  # noqa: F401  (register tables)

    import logging
    import time

    eng = engine()
    # On a fresh install Postgres may still be initialising when the services
    # start; wait for it instead of crashing and relying on a restart.
    for attempt in range(60):
        try:
            with eng.begin() as conn:
                conn.execute(text("CREATE EXTENSION IF NOT EXISTS postgis"))
            break
        except Exception as e:
            if attempt == 59:
                raise
            logging.getLogger(__name__).info("Database not ready (%s); retrying", type(e).__name__)
            time.sleep(2)
    Base.metadata.create_all(eng)
    # Additive upgrades for databases created by earlier versions. Each step is
    # idempotent. Replace with versioned migrations once the schema settles.
    with eng.begin() as conn:
        for stmt in UPGRADES:
            conn.execute(text(stmt))


UPGRADES = [
    "ALTER TYPE survey_status ADD VALUE IF NOT EXISTS 'awaiting_decode'",
    "ALTER TABLE surveys ADD COLUMN IF NOT EXISTS source_folder TEXT",
]


def get_session() -> Iterator[Session]:
    engine()
    assert _SessionLocal is not None
    with _SessionLocal() as session:
        yield session


@contextmanager
def session_scope() -> Iterator[Session]:
    engine()
    assert _SessionLocal is not None
    with _SessionLocal() as session:
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
