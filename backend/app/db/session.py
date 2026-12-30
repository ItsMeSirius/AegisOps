"""
Database engine and session management supporting SQLite and PostgreSQL.

Automatically adapts to ``Settings.DATABASE_URL`` changes (including isolated
pytest runs after ``get_settings.cache_clear()``) and provides explicit
``create_engine_from_url(url)`` factories for custom test fixtures.
"""

from __future__ import annotations

import threading
from collections.abc import Generator
from typing import Any

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import get_settings
from app.db.base import Base

_engine_lock = threading.Lock()
_cached_engine: Engine | None = None
_cached_url: str | None = None


def normalize_database_url(database_url: str) -> str:
    """Normalize PostgreSQL scheme variants to ``postgresql+psycopg://``."""
    raw = (database_url or "").strip()
    if not raw:
        return "sqlite:///./enterprise_it_support.db"
    if raw.startswith("postgres://"):
        return "postgresql+psycopg://" + raw[len("postgres://") :]
    if raw.startswith("postgresql://"):
        return "postgresql+psycopg://" + raw[len("postgresql://") :]
    return raw


def create_engine_from_url(database_url: str, *, echo: bool = False) -> Engine:
    """
    Create a configured SQLAlchemy ``Engine`` for SQLite or PostgreSQL.

    - SQLite sets ``check_same_thread=False``, enables ``PRAGMA foreign_keys=ON``,
      and uses ``StaticPool`` for in-memory databases.
    - PostgreSQL enables ``pool_pre_ping=True`` and connection pooling.
    """
    normalized_url = normalize_database_url(database_url)
    is_sqlite = normalized_url.lower().startswith("sqlite")

    if is_sqlite:
        kwargs: dict[str, Any] = {
            "connect_args": {"check_same_thread": False},
            "pool_pre_ping": True,
            "echo": echo,
        }
        if ":memory:" in normalized_url or "mode=memory" in normalized_url:
            kwargs["poolclass"] = StaticPool
        engine = create_engine(normalized_url, **kwargs)

        @event.listens_for(engine, "connect")
        def _enable_sqlite_fk(dbapi_connection: Any, _connection_record: Any) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        return engine

    return create_engine(
        normalized_url,
        pool_pre_ping=True,
        pool_size=10,
        max_overflow=20,
        pool_recycle=1800,
        echo=echo,
    )


def get_engine() -> Engine:
    """
    Return the active SQLAlchemy ``Engine``, rebuilding cleanly if
    ``get_settings().DATABASE_URL`` changed since last initialization.
    """
    global _cached_engine, _cached_url
    settings = get_settings()
    target_url = normalize_database_url(settings.DATABASE_URL)

    with _engine_lock:
        if _cached_engine is None or _cached_url != target_url:
            if _cached_engine is not None:
                _cached_engine.dispose()
            _cached_engine = create_engine_from_url(target_url, echo=settings.DEBUG)
            _cached_url = target_url
        return _cached_engine


def reset_engine() -> None:
    """Dispose and clear the cached engine (useful during test teardown)."""
    global _cached_engine, _cached_url
    with _engine_lock:
        if _cached_engine is not None:
            _cached_engine.dispose()
        _cached_engine = None
        _cached_url = None


class _DynamicSessionFactory:
    """Session factory that stays synchronized with the active ``get_engine()``."""

    def __init__(self) -> None:
        self._maker: sessionmaker[Session] = sessionmaker(
            autocommit=False,
            autoflush=False,
            expire_on_commit=False,
        )
        self._bound_engine: Engine | None = None
        self._manual_bind = False

    def _sync_maker(self) -> sessionmaker[Session]:
        if not self._manual_bind:
            engine = get_engine()
            if self._bound_engine is not engine:
                self._maker.configure(bind=engine)
                self._bound_engine = engine
        return self._maker

    def __call__(self, **kwargs: Any) -> Session:
        return self._sync_maker()(**kwargs)

    def configure(self, **kwargs: Any) -> None:
        """Configure the underlying ``sessionmaker`` (e.g., bind a custom test engine)."""
        self._maker.configure(**kwargs)
        if "bind" in kwargs:
            self._bound_engine = kwargs["bind"]
            self._manual_bind = kwargs["bind"] is not None

    def __getattr__(self, name: str) -> Any:
        return getattr(self._sync_maker(), name)


SessionLocal = _DynamicSessionFactory()


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a SQLAlchemy ``Session`` with clean teardown."""
    db = SessionLocal()
    try:
        yield db
    except Exception:
        if db.in_transaction():
            db.rollback()
        raise
    finally:
        db.close()


def init_db(engine: Engine | None = None) -> None:
    """Create all ORM tables on the target engine (intended for local dev/tests)."""
    import app.db.models  # noqa: F401  -- ensure all 14 models register on Base.metadata

    target_engine = engine or get_engine()
    Base.metadata.create_all(bind=target_engine)
