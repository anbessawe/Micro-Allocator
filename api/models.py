"""SQLAlchemy ORM models for the ledger and financial tracker."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from api.database import Base, MoneyColumn, SharesColumn


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class KVState(Base):
    __tablename__ = "kv_state"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False, default="")


class RefRegistry(Base):
    __tablename__ = "ref_registry"

    ref_id: Mapped[str] = mapped_column(String(160), primary_key=True)
    ts: Mapped[str] = mapped_column(String(64), nullable=False, default="")


class LedgerEntry(Base):
    __tablename__ = "ledger"
    __table_args__ = (
        Index("idx_ledger_ref", "ref_id"),
        Index("idx_ledger_ts", "ts"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    ticker: Mapped[str] = mapped_column(String(16), nullable=False, default="")
    engine: Mapped[str] = mapped_column(String(16), nullable=False, default="")
    usd: Mapped[object] = mapped_column(MoneyColumn, nullable=False)
    shares: Mapped[object] = mapped_column(SharesColumn, nullable=False)
    pnl: Mapped[object] = mapped_column(MoneyColumn, nullable=False)
    ref_id: Mapped[str] = mapped_column(String(160), nullable=False, default="")


class Position(Base):
    __tablename__ = "positions"

    ticker: Mapped[str] = mapped_column(String(16), primary_key=True)
    engine: Mapped[str] = mapped_column(String(16), primary_key=True)
    shares: Mapped[object] = mapped_column(SharesColumn, nullable=False)
    basis: Mapped[object] = mapped_column(MoneyColumn, nullable=False)
    stop_price: Mapped[Optional[object]] = mapped_column(MoneyColumn, nullable=True)


class WashLock(Base):
    __tablename__ = "wash_locks"

    ticker: Mapped[str] = mapped_column(String(16), primary_key=True)
    unlock_date: Mapped[str] = mapped_column(String(10), nullable=False)


class FinancialCategory(Base):
    __tablename__ = "financial_categories"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    is_income: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    parent_category: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )


class Transaction(Base):
    __tablename__ = "transactions"
    __table_args__ = (
        Index("idx_transactions_date", "date"),
        Index("idx_transactions_category", "category"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    date: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    description: Mapped[str] = mapped_column(Text, nullable=False)
    amount: Mapped[object] = mapped_column(MoneyColumn, nullable=False)
    category: Mapped[str] = mapped_column(String(80), nullable=False)
    subcategory: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    is_child_support: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    source: Mapped[str] = mapped_column(String(40), nullable=False, default="Manual")
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    #: Deterministic hash for CSV/document imports; NULL for manual entries.
    import_hash: Mapped[Optional[str]] = mapped_column(
        String(64), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )


class MerchantRule(Base):
    """Maps a merchant/description pattern to a tracker category."""

    __tablename__ = "merchant_rules"
    __table_args__ = (
        UniqueConstraint("pattern", name="uq_merchant_rules_pattern"),
        Index("idx_merchant_rules_category", "category"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    #: Normalized lowercase pattern matched as a substring of descriptions.
    pattern: Mapped[str] = mapped_column(String(120), nullable=False)
    category: Mapped[str] = mapped_column(String(80), nullable=False)
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )


class AppSetting(Base):
    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )


class RecurringEntry(Base):
    __tablename__ = "recurring_entries"
    __table_args__ = (
        Index("idx_recurring_kind", "kind"),
        Index("idx_recurring_start", "start_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[str] = mapped_column(String(80), nullable=False)
    amount: Mapped[object] = mapped_column(MoneyColumn, nullable=False)
    start_date: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    duration_months: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    #: ``monthly`` (default), ``quarterly``, ``annual`` or ``one_time``.
    cadence: Mapped[str] = mapped_column(String(16), nullable=False, default="monthly")
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )


class NamedScenario(Base):
    """A saved forecast-playground what-if for one section."""

    __tablename__ = "named_scenarios"
    __table_args__ = (
        UniqueConstraint("section", "name", name="uq_named_scenarios_section_name"),
        Index("idx_named_scenarios_section", "section"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    section: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    payload: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )


class ForecastSnapshot(Base):
    """
    A saved-forecast snapshot for one calendar month, used by the
    forecast-vs-actual calibration.

    One row per (section, month): the saved plan's projection for that
    calendar month, captured at "Save assumptions" time (and refreshed by
    the daily runner). ``currency`` is always USD — the projection is
    domestic throughout.
    """

    __tablename__ = "forecast_snapshots"
    __table_args__ = (
        UniqueConstraint("section", "month", name="uq_forecast_snapshots_section_month"),
        Index("idx_forecast_snapshots_section", "section"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    section: Mapped[str] = mapped_column(String(32), nullable=False)
    #: ``YYYY-MM`` calendar month the projection describes.
    month: Mapped[str] = mapped_column(String(7), nullable=False)
    #: Projected metric for the month: income / payments / net cash flow /
    #: investment value / net worth, per the section.
    projected_value: Mapped[object] = mapped_column(MoneyColumn, nullable=False)
    #: One-line assumption provenance captured with the projection.
    provenance: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )
