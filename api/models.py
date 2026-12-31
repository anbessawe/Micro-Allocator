"""SQLAlchemy ORM models for the ledger and financial tracker."""

from __future__ import annotations

from datetime import date, datetime, UTC
from typing import Optional

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy import func as sa_func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from api.database import Base, DecimalText, MoneyColumn, SharesColumn


def _utcnow() -> datetime:
    return datetime.now(UTC)


class KVState(Base):
    __tablename__ = "kv_state"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False, default="")
    #: §12.7zzz8: the merge's parity column — the retired ``app_settings``
    #: table's ``updated_at``. Only the section-settings readers stamp it
    #: today; the scalars' writers leave it at the insert default. The
    #: server_default lets RAW SQL inserts (the migration runner's own
    #: DDL) satisfy the NOT NULL without going through the ORM default.
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        onupdate=_utcnow,
        server_default=sa_func.current_timestamp(),
    )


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


class FinancialInstitution(Base):
    """§12.7zvv: one FINANCIAL INSTITUTION — the tier the user thinks of
    as "an account" (Bank of America, Navy Federal Credit Union, Capital
    One). The parent of every account: an institution can hold MANY
    accounts (a checking, a savings, a card that was lost and reissued —
    each a new account row under the SAME institution). Identity is the
    canonical name; :class:`FinancialInstitutionAlias` folds the name
    variants ("NFCU" / "Navy Federal Credit Union") onto ONE entity, so
    every import stamps the same institution even when the statement's
    spelling drifts.
    """

    __tablename__ = "financial_institutions"
    __table_args__ = (
        UniqueConstraint("canonical_name", name="uq_financial_institutions_name"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    #: The canonical institution name (e.g. "Capital One").
    canonical_name: Mapped[str] = mapped_column(String(120), nullable=False)
    #: Name variants that resolve to this entity (the alias families —
    #: "NFCU", "Navy Federal Credit Union"). One row per variant.
    aliases: Mapped[list[FinancialInstitutionAlias]] = relationship(
        back_populates="institution", cascade="all, delete-orphan"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )


class FinancialInstitutionAlias(Base):
    """One alias variant of a :class:`FinancialInstitution`'s name."""

    __tablename__ = "financial_institution_aliases"
    __table_args__ = (
        UniqueConstraint("name", name="uq_financial_institution_aliases_name"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    #: The variant name as written (e.g. "NFCU").
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    #: The institution this variant resolves to.
    financial_institution_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("financial_institutions.id"), nullable=False, index=True
    )
    institution: Mapped[FinancialInstitution] = relationship(back_populates="aliases")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )


class Account(Base):
    """One banking/loan/card account — the backbone of the Banking section.

    Every imported transaction can bind to an account (S1); account types
    group the Banking report (checking/savings/credit_card/mortgage/
    investment/employer/other). ``account_number`` is the natural key the
    import pipeline parses automatically (D11); uniqueness is enforced on
    the normalized ``(financial_institution, account_number)`` pair by the
    service. §12.7zvv: the institution tier is the first-class
    :class:`FinancialInstitution` — a card lost and reissued is a NEW
    account row under the SAME institution, so the institution never
    duplicates while the number updates.
    """

    __tablename__ = "accounts"
    __table_args__ = (
        Index("idx_accounts_kind", "kind"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    #: §12.7zvv: the financial institution this account belongs to (the
    #: tier the user thinks of as "an account" — Capital One, NFCU, BOA).
    #: The service always resolves an entity on create/update; the column
    #: stays nullable at the DB level (the 0021 backfill populates every
    #: row — SQLite batch mode cannot add a NOT NULL FK in place).
    financial_institution_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("financial_institutions.id"), nullable=True, index=True
    )
    #: The institution's canonical name (denormalized read cache for the
    #: display fallbacks — ``financial_institution.canonical_name`` is the
    #: source of truth; kept in sync by the service on create/update).
    institution: Mapped[str] = mapped_column(String(120), nullable=False)
    #: Account type discriminator (see :data:`api.schemas.ACCOUNT_KINDS`).
    kind: Mapped[str] = mapped_column(String(24), nullable=False, default="other")
    #: Account/card number as parsed from statements or the CSV card column
    #: (digits and spaces, trimmed); "" when the institution never shows one.
    account_number: Mapped[str] = mapped_column(String(40), nullable=False, default="")
    #: User-facing label (e.g. "BOA Checking 3340 2895 5110").
    label: Mapped[str] = mapped_column(String(120), nullable=False)
    #: Optional user-chosen name (e.g. "Capital One"); the top display
    #: precedence for every account surface (transfer rows, cash view,
    #: settings). "" falls back to the label, then institution + number.
    display_name: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    #: Asset accounts count toward net worth (banking/investment side).
    is_asset: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    #: Mortgage-kind extras: interest rate percent (Decimal text) and the
    #: lender/loan numbers from the statement. Nullable for other kinds.
    interest_rate_percent: Mapped[Optional[object]] = mapped_column(
        DecimalText(9, 4), nullable=True
    )
    lender: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    loan_number: Mapped[str] = mapped_column(String(60), nullable=False, default="")
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    #: Slice A (§12.7l): the account's latest known balance as Decimal TEXT
    #: (statement-derived or a manual entry); NULL until one is recorded.
    #: Money never uses float, per the financial-ledger rule.
    balance: Mapped[Optional[object]] = mapped_column(MoneyColumn, nullable=True)
    #: The ``YYYY-MM-DD`` date the stored ``balance`` belongs to.
    balance_as_of: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )


class FinancialCategory(Base):
    __tablename__ = "financial_categories"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    is_income: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    #: S2 third sign class (§5.1/D2): a transfer category accepts EITHER
    #: sign (inter-account money movement) and is excluded from the
    #: Incomes/Payments reports and Overall flows. Mutually exclusive
    #: with ``is_income`` (a transfer category is never an income one).
    is_transfer: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    #: §12.7c sign-mismatch sink: a category that accepts EITHER sign
    #: (refunds/credits/reversals — money back INTO the card — land on a
    #: sign-flipped export) while still appearing in the reports as
    #: INCOME, unlike ``is_transfer`` (transfers leave both buckets).
    #: Mutually exclusive with ``is_transfer``.
    sign_agnostic: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    parent_category: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    #: §12.7zo: the category's main bucket — ``deposit`` (money coming in),
    #: ``payment`` (money going out) or ``loan`` (mortgage / debt servicing).
    #: Sits BESIDE the sign classes (``is_income``/``is_transfer``/
    #: ``sign_agnostic`` keep the sign validation; the bucket groups the
    #: vocabulary by relatedness so imports and reports can file rows by
    #: account world). Seeded per :data:`api.seed.CATEGORY_BUCKETS`; a
    #: missing value (legacy rows) reads as ``"payment"``.
    bucket: Mapped[str] = mapped_column(String(16), nullable=False, default="payment")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )


class Transaction(Base):
    __tablename__ = "transactions"
    __table_args__ = (
        Index("idx_transactions_date", "date"),
        Index("idx_transactions_category", "category"),
        Index("idx_transactions_bucket", "bucket"),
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
    #: Owning import batch (revert grouping); NULL for manual entries.
    #: §12.7zzz10: ``ON DELETE SET NULL`` — the batch dies, its rows
    #: survive UNBOUND (the revert contract).
    import_batch_id: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey("import_batches.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    #: Owning account (S1 accounts backbone); NULL until bound/backfilled.
    account_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("accounts.id"), nullable=True, index=True
    )
    #: §12.7zvv: the financial institution this row belongs to — stamped
    #: at import (the identified account's institution, else the import's
    #: account label's institution). NULL for manual rows until bound or
    #: backfilled; the grid's Financial-institution column reads it.
    financial_institution_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("financial_institutions.id"), nullable=True, index=True
    )
    #: S4 (§5.1/R1): the income source this deposit belongs to (employer,
    #: client, person); NULL leaves the deposit ``Unassigned``. A source
    #: is *where* money came from — distinct from ``category`` (*what
    #: kind* it is).
    source_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("income_sources.id"), nullable=True, index=True
    )
    #: S2 (§5.1/D2): the transfer row this leg belongs to; NULL for every
    #: non-transfer transaction. A paired transfer links two legs here.
    #: §12.7zzz10: ``ON DELETE SET NULL`` — the pair row dies, its legs
    #: survive as standalone transfer rows (the ``delete_transfer``
    #: contract).
    transfer_pair_id: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey("transfers.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    #: §12.7zo: the main bucket this transaction was tagged with at import
    #: time (``deposit``/``payment``/``loan``), derived from the bound
    #: account's kind (debit/savings/employer/investment → deposit,
    #: checking/credit → payment, mortgage → loan) and falling back to the
    #: category's bucket when unbound. NULL for manual entries and legacy
    #: rows. A context tag for reconciliation/binding — the sign validation
    #: stays on the category axis (a Deposit-bucket row can still carry a
    #: negative amount: a payment). Indexed via ``idx_transactions_bucket``
    #: in ``__table_args__`` (the repo's explicit-index convention —
    #: ``index=True`` would autogenerate a differently-named index and
    #: fail the migration parity test).
    bucket: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    #: S2 leg direction within a transfer pair: ``"inflow"`` (money into
    #: the leg's account), ``"outflow"`` or ``"transfer"`` (single-leg /
    #: unpaired transfer rows). NULL for non-transfer transactions.
    direction: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    #: §12.7zvv: the last-edit timestamp (the grid's Audit column —
    #: "Imported … · edited …"). NULL until the row is first edited; the
    #: mutators stamp it.
    updated_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class Transfer(Base):
    """One inter-account money movement (S2 / §5.1 / D2+D10).

    A transfer is ONE row here plus the pair link on its two transaction
    legs (``Transaction.transfer_pair_id``). It is excluded from the
    Incomes/Payments reports and Overall flows and counted once in net
    worth. ``from_account_id`` is the account the money leaves,
    ``to_account_id`` the account it enters; either may be NULL while the
    legs are still unbound (backfilled from Banking settings). Money is
    Decimal TEXT like every other amount column.
    """

    __tablename__ = "transfers"
    __table_args__ = ()

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    from_account_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("accounts.id"), nullable=True, index=True
    )
    to_account_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("accounts.id"), nullable=True, index=True
    )
    amount: Mapped[object] = mapped_column(MoneyColumn, nullable=False)
    transfer_date: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )


class IncomeSource(Base):
    """One income source — the R1/R2 "source" axis (§5.1).

    A source is *where* money came from (employer, client, person); the
    ``FinancialCategory`` axis stays *what kind* it is. ``kind``
    discriminates W-2 employers (``w2_employer`` — the D5 gross-baseline
    carriers) from personal deposits and anything else.
    """

    __tablename__ = "income_sources"
    __table_args__ = (
        Index("uq_income_sources_name", "name", unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    #: Display name (employer, client, person); unique, enforced here and
    #: case-insensitively by the service layer.
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    #: Source kind discriminator (see :data:`api.schemas.INCOME_SOURCE_KINDS`).
    kind: Mapped[str] = mapped_column(String(20), nullable=False, default="other")
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )


class IncomeAllocation(Base):
    """One gross-to-net allocation slice of a transaction (§5.1/R1).

    One row per (transaction, allocation): a paycheck transaction can
    split into 401k + healthcare + deferred comp + garnishment + taxes
    + the net deposit. Allocation *names* are the editable
    ``kv_state["income_allocations"]`` vocabulary (D12); amounts are
    Decimal TEXT. Rows are deleted together with their transaction.
    """

    __tablename__ = "income_allocations"
    __table_args__ = (
        Index("idx_income_allocations_transaction_id", "transaction_id"),
        Index("idx_income_allocations_allocation", "allocation"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    #: §12.7zzz10: ``ON DELETE CASCADE`` — an allocation dies with its
    #: transaction (the S4/R1 rule, now enforced by the FK too; the
    #: services' hand-delete stays the explicit contract).
    transaction_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("transactions.id", ondelete="CASCADE"), nullable=False
    )
    #: Vocabulary member of ``kv_state["income_allocations"]``.
    allocation: Mapped[str] = mapped_column(String(80), nullable=False)
    amount: Mapped[object] = mapped_column(MoneyColumn, nullable=False)


class ImportBatch(Base):
    """One CSV/statement import commit; rows are grouped by ``import_batch_id``.

    A batch makes a bad import revertable: deleting its transactions lets the
    same file re-import cleanly (the dedupe hash multiset no longer blocks it).
    """

    __tablename__ = "import_batches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    #: ``"csv"`` for the CSV importer, ``"statement"`` for document bank rows.
    source_kind: Mapped[str] = mapped_column(
        String(24), nullable=False, default="csv"
    )
    filename: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    #: The import's account label — up to ``Account.label``'s 120 (a combined
    #: multi-account statement's label can legitimately run long).
    account: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    #: Transaction source label (``"CSV Import"`` / ``"Statement Import"`` / custom).
    source_label: Mapped[str] = mapped_column(String(40), nullable=False, default="CSV Import")
    transaction_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    #: Set when the batch was reverted (its transactions deleted).
    reverted_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    #: §12.7zh: the document_imports audit row this batch was committed
    #: from (null for the standalone CSV path) — the join key that lets
    #: the history tab render batches + document audit rows in ONE table.
    document_import_id: Mapped[Optional[int]] = mapped_column(
        Integer, nullable=True, index=True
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


class RecurringEntry(Base):
    __tablename__ = "recurring_entries"
    __table_args__ = (
        Index("idx_recurring_kind", "kind"),
        Index("idx_recurring_start", "start_date"),
        Index("idx_recurring_account_id", "account_id"),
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
    #: S3 (§5.5/R4): the account this schedule pays into/from — the deposit
    #: and loan reconciliation compare bound schedules against bound
    #: transaction rows. NULL until bound (the backfill surface).
    account_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("accounts.id"), nullable=True
    )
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


class TaxDocument(Base):
    """A W-2 or 1099-INT/DIV tax record, keyed by (tax_year, issuer, form_type)."""

    __tablename__ = "tax_documents"
    __table_args__ = (
        UniqueConstraint(
            "tax_year", "issuer", "form_type", name="uq_tax_documents_year_issuer_form"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tax_year: Mapped[int] = mapped_column(Integer, nullable=False)
    issuer: Mapped[str] = mapped_column(String(120), nullable=False)
    ein: Mapped[str] = mapped_column(String(20), nullable=False, default="")
    state: Mapped[str] = mapped_column(String(40), nullable=False, default="")
    #: W-2 box money fields; all nullable when the box is absent.
    box1_wages: Mapped[Optional[object]] = mapped_column(MoneyColumn, nullable=True)
    box2_federal_withheld: Mapped[Optional[object]] = mapped_column(
        MoneyColumn, nullable=True
    )
    box3_ss_wages: Mapped[Optional[object]] = mapped_column(MoneyColumn, nullable=True)
    box4_ss_tax: Mapped[Optional[object]] = mapped_column(MoneyColumn, nullable=True)
    box5_medicare_wages: Mapped[Optional[object]] = mapped_column(
        MoneyColumn, nullable=True
    )
    box6_medicare_tax: Mapped[Optional[object]] = mapped_column(
        MoneyColumn, nullable=True
    )
    box16_state_wages: Mapped[Optional[object]] = mapped_column(
        MoneyColumn, nullable=True
    )
    box17_state_tax: Mapped[Optional[object]] = mapped_column(
        MoneyColumn, nullable=True
    )
    form_type: Mapped[str] = mapped_column(String(16), nullable=False, default="W-2")
    #: Fingerprint of the source document bytes (sha256 hex).
    source_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )


class MortgageStatement(Base):
    """One mortgage statement extraction, keyed by its source fingerprint.

    Slice A of the mortgage re-architecture: the commit is a FINGERPRINT
    UPSERT (:func:`api.services.process_doc._commit_mortgage`) — committing
    the same document again updates this row in place instead of doubling
    it. ``updated_at`` records the last upsert; the past payments live in
    :class:`MortgageStatementPayment` (replaced wholesale on every upsert).
    """

    __tablename__ = "mortgage_statements"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    lender: Mapped[str] = mapped_column(String(120), nullable=False)
    loan_number: Mapped[str] = mapped_column(String(60), nullable=False, default="")
    statement_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    due_day: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    total_payment: Mapped[Optional[object]] = mapped_column(MoneyColumn, nullable=True)
    principal: Mapped[Optional[object]] = mapped_column(MoneyColumn, nullable=True)
    interest: Mapped[Optional[object]] = mapped_column(MoneyColumn, nullable=True)
    escrow: Mapped[Optional[object]] = mapped_column(MoneyColumn, nullable=True)
    remaining_balance: Mapped[Optional[object]] = mapped_column(
        MoneyColumn, nullable=True
    )
    interest_rate_percent: Mapped[Optional[object]] = mapped_column(
        DecimalText(9, 4), nullable=True
    )
    #: §12.7zxn: the loan's maturity date (the Account Information
    #: section's "Maturity Date" line; nullable — the statement may print
    #: none).
    maturity_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    #: §12.7zpq (slice B): the loan family — mortgage/auto/student/card.
    #: NOT NULL with a server default: the pre-slice rows read as
    #: mortgages (the table's original contract) until a re-commit
    #: records the extracted family.
    loan_type: Mapped[str] = mapped_column(
        String(20), nullable=False, default="mortgage", server_default="mortgage"
    )
    source_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    #: Last fingerprint-upsert time (null until a re-commit updates the row).
    updated_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True, onupdate=_utcnow
    )
    #: §12.7zzz11: the payment-history children (statement order) — the
    #: N+1 the mortgage-statements LIST endpoint + the debt summary used
    #: to run per statement. ``lazy="select"`` (the default) keeps every
    #: existing ``model_validate`` path working; the readers that want
    #: ONE query use ``selectinload`` instead of touching the attribute.
    payments: Mapped[list[MortgageStatementPayment]] = relationship(
        back_populates="statement",
        order_by="MortgageStatementPayment.payment_date.asc(), MortgageStatementPayment.id.asc()",
        cascade="all, delete-orphan",
    )
    #: §12.7zzz11: the Transaction Activity lines (date order) — same
    #: contract as ``payments``.
    activity: Mapped[list[MortgageStatementActivity]] = relationship(
        back_populates="statement",
        order_by="MortgageStatementActivity.activity_date.asc(), MortgageStatementActivity.id.asc()",
        cascade="all, delete-orphan",
    )


class MortgageStatementPayment(Base):
    """One past-payment row of a mortgage statement's payment history.

    The statement's Payment History / Transaction Ledger section lands
    here (``LoanFields.payment_history``) instead of masquerading as
    the due-payment breakdown. Insert-only alongside its parent — the
    parent's fingerprint upsert deletes the statement's existing children
    and re-inserts them, so the children never upsert on their own.
    ``ON DELETE CASCADE`` drops them with the statement row.
    """

    __tablename__ = "mortgage_statement_payments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    statement_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("mortgage_statements.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    #: §12.7zzz11: the parent statement (the back-reference of the
    #: ``MortgageStatement.payments`` relationship).
    statement: Mapped[MortgageStatement] = relationship(back_populates="payments")
    #: The payment date (nullable — the statement may print none).
    payment_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    #: §12.7zvw: the last-month Principal leg (MoneyColumn, nullable —
    #: renamed from ``principal_and_interest``, which always held the
    #: breakdown's Principal figure, never a P&I sum).
    principal: Mapped[Optional[object]] = mapped_column(
        MoneyColumn, nullable=True
    )
    #: §12.7zvw: the last-month Interest leg (MoneyColumn, nullable —
    #: renamed from ``ytd_interest``, which the extraction always filled
    #: with the statement's "Paid Last Month" Interest column).
    interest: Mapped[Optional[object]] = mapped_column(
        MoneyColumn, nullable=True
    )
    #: The escrow/taxes+insurance portion (MoneyColumn, nullable).
    escrow: Mapped[Optional[object]] = mapped_column(MoneyColumn, nullable=True)
    #: The payment total (MoneyColumn, nullable).
    total: Mapped[Optional[object]] = mapped_column(MoneyColumn, nullable=True)
    #: §12.7zvw: the "Paid Year to Date" Interest figure (MoneyColumn,
    #: nullable — NEW: the YTD column has four components, the interest
    #: one had no home until this slice).
    ytd_interest: Mapped[Optional[object]] = mapped_column(
        MoneyColumn, nullable=True
    )
    #: §12.7zxn: the breakdown's "Paid Year to Date" column figures —
    #: the YTD totals the extraction used to drop (the user: "you can see
    #: the YTD is 17,935.77 and it's ignoring that").
    ytd_principal: Mapped[Optional[object]] = mapped_column(
        MoneyColumn, nullable=True
    )
    ytd_escrow: Mapped[Optional[object]] = mapped_column(
        MoneyColumn, nullable=True
    )
    ytd_total: Mapped[Optional[object]] = mapped_column(
        MoneyColumn, nullable=True
    )


class MortgageStatementActivity(Base):
    """One Transaction Activity line of a mortgage statement (§12.7zxn).

    The statement's Transaction Activity ledger (e.g. NewRez's "Transaction
    Activity (11/03/2026 - 12/04/2026)" — Date / Description / Charges /
    Payments) lands here instead of vanishing. Insert-only alongside the
    statement row — the parent's fingerprint upsert deletes the statement's
    existing lines and re-inserts them (same replace contract as
    :class:`MortgageStatementPayment`). ``ON DELETE CASCADE`` drops them
    with the statement row.
    """

    __tablename__ = "mortgage_statement_activities"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    statement_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("mortgage_statements.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    #: §12.7zzz11: the parent statement (the back-reference of the
    #: ``MortgageStatement.activity`` relationship).
    statement: Mapped[MortgageStatement] = relationship(back_populates="activity")
    #: The activity line's date (nullable — the line may print none).
    activity_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    #: The line's description as printed on the statement.
    description: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    #: The line's Charges amount (money applied out; MoneyColumn, nullable).
    charges: Mapped[Optional[object]] = mapped_column(MoneyColumn, nullable=True)
    #: The line's Payments amount (money paid in; MoneyColumn, nullable).
    payments: Mapped[Optional[object]] = mapped_column(MoneyColumn, nullable=True)


class DocumentImport(Base):
    """Audit/history row for every committed document upload."""

    __tablename__ = "document_imports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    filename: Mapped[str] = mapped_column(String(200), nullable=False)
    #: Fingerprint of the source document bytes (sha256 hex).
    source_sha256: Mapped[str] = mapped_column(
        String(64), nullable=False, index=True
    )
    kind: Mapped[str] = mapped_column(String(24), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="committed")
    #: Newline-joined reconciliation warnings.
    warnings: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
