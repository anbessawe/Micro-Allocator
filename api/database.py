"""
Database engine, session factory and Decimal-safe SQLAlchemy column types.

Money and share quantities are bound as Python ``Decimal`` values and stored as
PostgreSQL ``NUMERIC`` columns. For SQLite (the local fallback — the suite
that used to exercise it died §12.7zzz21; the BDD walk runs the real path).
they are stored as TEXT so SQLite never coerces money to binary float.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Iterator, Optional

from sqlalchemy import Numeric, String, create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool
from sqlalchemy.types import TypeDecorator

from api.config import get_settings


MONEY_SCALE = Decimal("0.01")


def parse_decimal(value: object, *, field: str = "value") -> Decimal:
    """Convert an external value into a finite Decimal without float math."""
    if isinstance(value, bool):
        raise ValueError(f"{field} must be a decimal number")
    if isinstance(value, Decimal):
        parsed = value
    elif isinstance(value, float):
        raise ValueError(f"{field} must be provided as a decimal string, not a float")
    else:
        try:
            parsed = Decimal(str(value).strip())
        except (InvalidOperation, TypeError, ValueError) as exc:
            raise ValueError(f"{field} must be a decimal number") from exc
    if not parsed.is_finite():
        raise ValueError(f"{field} must be finite")
    return parsed


def money(value: object, *, field: str = "amount") -> Decimal:
    """Parse and quantize a monetary value to cents (ROUND_HALF_UP)."""
    return parse_decimal(value, field=field).quantize(MONEY_SCALE, rounding=ROUND_HALF_UP)


class DecimalText(TypeDecorator[Decimal]):
    """Store Decimals as PostgreSQL NUMERIC, or TEXT on SQLite."""

    impl = String
    cache_ok = True

    def __init__(self, precision: int = 18, scale: int = 2) -> None:
        super().__init__()
        self.precision = precision
        self.scale = scale

    def load_dialect_impl(self, dialect):  # type: ignore[no-untyped-def]
        if dialect.name == "postgresql":
            return dialect.type_descriptor(Numeric(self.precision, self.scale))
        return dialect.type_descriptor(String(96))

    def process_bind_param(self, value, dialect):  # type: ignore[no-untyped-def]
        if value is None:
            return None
        parsed = parse_decimal(value)
        if dialect.name == "postgresql":
            return parsed.quantize(
                Decimal(1).scaleb(-self.scale), rounding=ROUND_HALF_UP
            )
        return format(parsed, "f")

    def process_result_value(self, value, dialect):  # type: ignore[no-untyped-def]
        if value is None:
            return None
        return parse_decimal(value)


MoneyColumn = DecimalText(18, 2)
SharesColumn = DecimalText(28, 9)


class Base(DeclarativeBase):
    """Declarative base for all ORM models."""


def build_engine(database_url: str) -> Engine:
    """Create a SQLAlchemy engine with safe SQLite test defaults."""
    if not database_url:
        raise ValueError("database_url must not be empty")
    if database_url.startswith("sqlite"):
        connect_args = {"check_same_thread": False}
        if ":memory:" in database_url:
            engine = create_engine(
                database_url,
                connect_args=connect_args,
                poolclass=StaticPool,
                future=True,
            )
        else:
            engine = create_engine(
                database_url, connect_args=connect_args, future=True
            )
        with engine.connect() as conn:
            conn.exec_driver_sql("PRAGMA foreign_keys=ON")
        return engine
    return create_engine(database_url, pool_pre_ping=True, future=True)


settings = get_settings()
engine = build_engine(settings.database_url)
SessionLocal = sessionmaker(
    bind=engine, autoflush=False, expire_on_commit=False, class_=Session
)


def get_db() -> Iterator[Session]:
    """FastAPI dependency yielding a short-lived SQLAlchemy session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db(target_engine: Optional[Engine] = None) -> None:
    """Apply schema changes and seed default state/categories idempotently.

    PostgreSQL databases are migrated through Alembic (see ``api.migrations``)
    so existing tables evolve safely; SQLite local databases keep using
    ``create_all`` (the migration head's parity is the deploy's startup check).
    """
    # Import models lazily to avoid circular imports during module loading.
    from api import models  # noqa: F401
    from api.backfills import run_backfills
    from api.migrations import run_migrations
    from api.seed import seed_defaults

    db_engine = target_engine or engine
    if db_engine.dialect.name == "postgresql":
        run_migrations(db_engine)
    else:
        Base.metadata.create_all(bind=db_engine)
    factory = sessionmaker(
        bind=db_engine, autoflush=False, expire_on_commit=False, class_=Session
    )
    with factory() as db:
        seed_defaults(db)
        run_backfills(db)
        db.commit()
