"""Pydantic request/response schemas for the FastAPI service."""

from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Dict, List, Literal, Optional, Sequence, Tuple

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)


def _strict_decimal(value: object, field_name: str = "value") -> Decimal:
    """Reject JSON floats so money always arrives as an exact decimal string."""
    if isinstance(value, bool):
        raise ValueError(f"{field_name} must be a decimal number")
    if isinstance(value, float):
        raise ValueError(f"{field_name} must be sent as a decimal string")
    try:
        parsed = Decimal(str(value).strip())
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError(f"{field_name} must be a decimal number") from exc
    if not parsed.is_finite():
        raise ValueError(f"{field_name} must be finite")
    return parsed


class LoginRequest(BaseModel):
    username: str = ""
    password: str


class PasswordChangeRequest(BaseModel):
    """Current + new (+ confirm) password for the UI change-password form.

    All three arrive as plain strings (never JSON floats — the strict-decimal
    helpers don't apply here); validation lives in the route so the errors
    carry the form's wording.
    """

    current_password: str
    new_password: str
    confirm_password: str


class UserResponse(BaseModel):
    authenticated: bool
    username: str = ""
    configured: bool = True


class PayoutRequest(BaseModel):
    amount: Decimal

    @field_validator("amount", mode="before")
    @classmethod
    def _validate_amount(cls, value: object) -> Decimal:
        parsed = _strict_decimal(value, "amount")
        if parsed <= Decimal("0.00"):
            raise ValueError("Payout amount must be positive")
        return parsed


class PauseRequest(BaseModel):
    paused: bool


class TradingModeRequest(BaseModel):
    mode: Literal["paper", "live", "off"]
    password: str = ""


class TradingModeResponse(BaseModel):
    mode: str
    ledger_reset: bool = False


class DepositRequest(BaseModel):
    amount: Decimal
    voo_price: Optional[Decimal] = None

    @field_validator("amount", mode="before")
    @classmethod
    def _validate_amount(cls, value: object) -> Decimal:
        parsed = _strict_decimal(value, "amount")
        if parsed <= Decimal("0.00"):
            raise ValueError("Deposit amount must be positive")
        return parsed

    @field_validator("voo_price", mode="before")
    @classmethod
    def _validate_voo_price(cls, value: object) -> Optional[Decimal]:
        if value is None:
            return None
        parsed = _strict_decimal(value, "voo_price")
        if parsed <= Decimal("0.00"):
            raise ValueError("VOO price must be positive")
        return parsed


class BucketsResponse(BaseModel):
    principal: Decimal
    net_taxable: Decimal
    tax_escrow: Decimal
    safe_to_pocket: Decimal
    unrealized: Decimal


class ScorecardPoint(BaseModel):
    month: str
    principal_floor: Decimal
    expected_target: Decimal
    blind_voo: Decimal
    actual_after_tax_net: Decimal


class ScorecardResponse(BaseModel):
    verdict: str
    exit_signal: Optional[str] = None
    actual_net: Decimal
    blind_voo: Decimal
    monthly: List[ScorecardPoint]


class PositionView(BaseModel):
    ticker: str
    engine: str
    shares: Decimal
    basis: Decimal
    stop_price: Optional[Decimal] = None
    price: Optional[Decimal] = None
    current_value: Optional[Decimal] = None
    unrealized: Optional[Decimal] = None


class EngineBalance(BaseModel):
    engine: str
    cash: Decimal


class WashLockView(BaseModel):
    ticker: str
    unlock_date: str
    active: bool


class LedgerEntryView(BaseModel):
    id: int
    ts: str
    kind: str
    ticker: str
    engine: str
    usd: Decimal
    shares: Decimal
    pnl: Decimal
    ref_id: str


class DashboardConfig(BaseModel):
    splits: Dict[str, Decimal]
    core_weights: Dict[str, Decimal]
    min_order: Decimal
    tax_rate: Decimal
    monthly_deposit: Decimal
    shield_ticker: str
    watchlist: List[str]


class WatchlistSuggestionScore(BaseModel):
    ticker: str
    score: Decimal
    mom_1d: Decimal
    mom_3m: Decimal
    mom_6m: Decimal
    vol_3m: Decimal


class WatchlistSuggestion(BaseModel):
    """A ranked watchlist proposal produced by the engine scanner."""

    tickers: List[str]
    scores: List[WatchlistSuggestionScore]
    notes: str
    generated_at: str
    universe_size: int


class WatchlistSuggestionResponse(BaseModel):
    suggestion: Optional[WatchlistSuggestion] = None
    last_scan: Optional[str] = None
    suppressed_reason: str = ""
    applied: bool = False


class WatchlistSuggestionApplyResponse(BaseModel):
    suggestion: WatchlistSuggestion
    watchlist: List[str]


# ---------------------------------------------------------------------------
# Slice B (§12.7n) — the investable-cash advisor
# ---------------------------------------------------------------------------


class InvestAdviceReserveRow(BaseModel):
    """One asset account's stored balance in the advisor's input summary."""

    account_id: int
    label: str
    #: The user-chosen name ("" when unset — label/institution show instead).
    display_name: str = ""
    institution: str
    kind: str
    #: The stored balance (null until a statement or manual entry records it).
    balance: Optional[Decimal] = None


class InvestAdviceResponse(BaseModel):
    """The deterministic investable-cash proposal plus the AI gate verdict.

    ``projected_month_end_cash`` is the sum of the recorded asset-account
    balances plus the net flow of every recurring schedule occurrence inside
    the projection month; ``surplus`` is that projection minus the
    ``emergency_reserve`` floor (never negative — a shortfall is a miss, not
    a debt to invest). The AI gate (omlx, temperature 0, fail-safe VETO)
    either approves the surplus or restates/vetoes it. Money is a decimal
    string end to end.
    """

    #: The month the projection targets (``YYYY-MM``).
    projection_month: str
    #: Sum of the recorded asset-account balances.
    current_cash: Decimal
    #: The per-account balances the projection started from.
    balances: List[InvestAdviceReserveRow]
    #: Net scheduled income/payments inside the projection month.
    scheduled_net: Decimal
    #: current_cash + scheduled_net.
    projected_month_end_cash: Decimal
    #: The emergency-reserve floor the move must keep intact.
    emergency_reserve: Decimal
    #: max(0, projected_month_end_cash − emergency_reserve).
    surplus: Decimal
    #: The surplus the UI/action should act on: the AI's restatement when it
    #: approved with a ``suggested_amount``, else the deterministic surplus.
    recommended_amount: Decimal
    #: ``True`` when the gate approved (the deterministic amount stands or
    #: was restated); ``False`` on VETO or any fail-safe error.
    ai_approved: bool
    #: The gate's reasoning ("" when the gate never ran).
    ai_reason: str


class InvestTransferRequest(BaseModel):
    """One-click invest action: move ``amount`` from the source account.

    ``from_account_id`` names the bank account the money leaves (created or
    picked by the caller); ``to_label``/``to_institution`` name the
    investment (brokerage) account, auto-created on first use. ``amount`` is
    a strict decimal string.
    """

    model_config = ConfigDict(extra="forbid")

    amount: Decimal
    from_account_id: int
    to_label: str = Field(default="Alpaca Investment", min_length=1, max_length=120)
    to_institution: str = Field(default="Alpaca", min_length=1, max_length=120)
    #: VOO price override (strict decimal string); omitted asks the broker.
    voo_price: Optional[Decimal] = None

    @field_validator("amount", "voo_price", mode="before")
    @classmethod
    def _validate_decimals(cls, value: object) -> Optional[Decimal]:
        if value is None:
            return None
        return _strict_decimal(value, "amount")


class InvestTransferResponse(BaseModel):
    """What the one-click invest action created."""

    transfer_id: int
    from_account_id: int
    to_account_id: int
    amount: Decimal
    voo_price: Decimal
    #: True when the ledger deposit recorded; False when already recorded.
    recorded: bool
    message: str


class DashboardResponse(BaseModel):
    mode: Literal["paper", "live", "off"]
    paused: bool
    regime: str
    buckets: BucketsResponse
    scorecard: ScorecardResponse
    positions: List[PositionView]
    engine_balances: List[EngineBalance]
    wash_locks: List[WashLockView]
    recent_ledger: List[LedgerEntryView]
    price_warnings: List[str]
    config: DashboardConfig


class CategoryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    description: str
    is_income: bool
    #: S2 third sign class (§5.1/D2): sign-agnostic transfer category,
    #: excluded from the income/payment reports. Mutually exclusive with
    #: ``is_income``.
    is_transfer: bool = False
    #: §12.7c sign-mismatch sink: sign-agnostic INCOME-side category (the
    #: seeded ``Refund``) — a refund is money coming back INTO the card, so
    #: it accepts either row sign and counts as income in the reports.
    #: Mutually exclusive with ``is_transfer``.
    sign_agnostic: bool = False
    parent_category: Optional[str] = None
    #: §12.7zo: the category's main bucket (``deposit``/``payment``/
    #: ``loan``). Sits beside the sign classes; legacy rows read
    #: ``"payment"``.
    bucket: str = "payment"
    #: Exact-name row count across transactions, merchant rules and
    #: recurring entries (attached by the router; 0 for a bare model).
    usage_count: int = 0


class CategoryCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=200)
    is_income: bool = False
    #: S2: create a transfer category (sign-agnostic; mutually exclusive
    #: with ``is_income`` — a transfer category is never an income one).
    is_transfer: bool = False
    #: §12.7c: create a sign-agnostic category (Refund et al.) — a refund
    #: is money back INTO the card, so it accepts either row sign and
    #: counts as income. Mutually exclusive with ``is_transfer``.
    sign_agnostic: bool = False
    #: §12.7zo: the main bucket. ``None`` (the default) derives it from the
    #: sign classes — income → ``deposit``, payment → ``payment``,
    #: transfer → ``payment`` — so the import mapping panel's create flow
    #: keeps working untouched.
    bucket: Optional[Literal["deposit", "payment", "loan"]] = None

    @field_validator("name", "description")
    @classmethod
    def _strip_text(cls, value: str) -> str:
        return value.strip()

    @model_validator(mode="after")
    def _reject_income_and_transfer(self) -> CategoryCreate:
        if self.is_income and self.is_transfer:
            raise ValueError("A category cannot be both income and transfer")
        return self


class CategoryDeleteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: Target category name for the deleted category's rows; ``None`` (or a
    #: blank string) means "move them to Uncategorized".
    replacement: Optional[str] = None

    @field_validator("replacement")
    @classmethod
    def _strip_replacement(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        stripped = value.strip()
        return stripped if stripped else None


class RecategorizeRequest(BaseModel):
    """Bulk re-tag request: move ``source`` category rows to ``target``."""

    model_config = ConfigDict(extra="forbid")

    source: str = Field(min_length=1, max_length=80)
    target: str = Field(min_length=1, max_length=80)
    #: Optional case-insensitive description substring narrowing the move
    #: to matching rows (None/blank moves the whole category).
    description_contains: Optional[str] = Field(default=None, max_length=120)

    @field_validator("source", "target")
    @classmethod
    def _strip_text(cls, value: str) -> str:
        return value.strip()


class RecategorizeResponse(BaseModel):
    """The number of transactions the re-tag moved."""

    model_config = ConfigDict(extra="forbid")

    categorized: int = 0
    #: Human-readable summary for the UI ("42 transactions → Transfers").
    message: str = ""


class TransactionCreate(BaseModel):
    date: datetime
    description: str = Field(min_length=1, max_length=300)
    amount: Decimal
    category: str = Field(min_length=1, max_length=80)
    subcategory: str = Field(default="", max_length=120)
    is_child_support: bool = False
    source: str = Field(default="Manual", max_length=40)
    notes: str = Field(default="", max_length=2000)
    #: S3 (§5.5/R4): the account this manual transaction binds to; NULL
    #: leaves the row unbound (the backfill surface assigns it later).
    account_id: Optional[int] = None
    #: S4 (§5.1/R1): the income source this deposit belongs to (employer,
    #: client, person); NULL leaves it ``Unassigned`` in the waterfall.
    source_id: Optional[int] = None
    #: S4 (§5.1/R1): gross-to-net allocation slices — one entry per
    #: vocabulary allocation (e.g. 401k, Healthcare, Taxes). Only valid on
    #: income-category transactions; the service validates each name
    #: against the ``kv_state`` vocabulary.
    allocations: List[IncomeAllocationEntry] = Field(default_factory=list)
    #: §12.7zxk: the direction bucket tag (``deposit``/``payment``/``loan``);
    #: null leaves the row untagged. The import path derives it at commit
    #: (account kind + sign, else the category's bucket); a manual entry may
    #: set it explicitly.
    bucket: Optional[Literal["deposit", "payment", "loan"]] = None

    @field_validator("amount", mode="before")
    @classmethod
    def _validate_amount(cls, value: object) -> Decimal:
        parsed = _strict_decimal(value, "amount")
        if parsed == Decimal("0.00"):
            raise ValueError("Transaction amount must not be zero")
        return parsed

    @field_validator("description", "category", "subcategory", "source", "notes")
    @classmethod
    def _strip_text(cls, value: str) -> str:
        return value.strip()


class TransactionUpdate(BaseModel):
    """Full editable surface for one transaction row (PUT ``/transactions/{id}``).

    Mirrors :class:`TransactionCreate` field-for-field (except ``date``,
    which is required here too — the UI pre-fills every field from the
    row). The service re-runs the sign/category validation so an edit
    that flips a row into a sign mismatch is rejected with 400.
    """

    model_config = ConfigDict(extra="forbid")

    date: datetime
    description: str = Field(min_length=1, max_length=300)
    amount: Decimal
    category: str = Field(min_length=1, max_length=80)
    subcategory: str = Field(default="", max_length=120)
    is_child_support: bool = False
    source: str = Field(default="Manual", max_length=40)
    notes: str = Field(default="", max_length=2000)
    #: S3 (§5.5/R4): the account this transaction binds to; null unbinds.
    account_id: Optional[int] = None
    #: S4 (§5.1/R1): the income source this deposit belongs to; null
    #: leaves it ``Unassigned`` in the waterfall.
    source_id: Optional[int] = None
    #: §12.7zxk: the direction bucket tag (``deposit``/``payment``/``loan``);
    #: null clears the tag. Full-row PUT — the UI pre-fills this from the
    #: row, so omitting it would silently null an imported bucket.
    bucket: Optional[Literal["deposit", "payment", "loan"]] = None

    @field_validator("amount", mode="before")
    @classmethod
    def _validate_amount(cls, value: object) -> Decimal:
        parsed = _strict_decimal(value, "amount")
        if parsed == Decimal("0.00"):
            raise ValueError("Transaction amount must not be zero")
        return parsed

    @field_validator("description", "category", "subcategory", "source", "notes")
    @classmethod
    def _strip_text(cls, value: str) -> str:
        return value.strip()


class TransactionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    date: datetime
    description: str
    amount: Decimal
    category: str
    subcategory: str
    is_child_support: bool
    source: str
    notes: str
    #: §12.7zxs: the deterministic import-hash column — the CSV/commit
    #: dedupe key; null for manual entries and legacy rows.
    import_hash: Optional[str] = None
    #: §12.7zxs: the owning import batch (revert grouping; null for manual
    #: entries) — the Banking grid's Batch column joins this to
    #: ``/api/imports/batches`` for the filename.
    import_batch_id: Optional[int] = None
    #: S2 (§5.1/D2): the transfer row this leg belongs to; null for every
    #: non-transfer transaction.
    transfer_pair_id: Optional[int] = None
    #: S2 leg direction within a transfer pair (``inflow``/``outflow``/
    #: ``transfer``); null for non-transfer transactions.
    direction: Optional[str] = None
    #: S3 (§5.5/R4): the account this transaction binds to; null until
    #: bound/backfilled from Banking settings.
    account_id: Optional[int] = None
    #: S4 (§5.1/R1): the income source this deposit belongs to; null
    #: leaves it ``Unassigned`` in the waterfall.
    source_id: Optional[int] = None
    #: §12.7zo: the import-time bucket tag (``deposit``/``payment``/
    #: ``loan``); null for manual entries and legacy rows. Derived from
    #: the bound account's kind at commit, else the category's bucket.
    bucket: Optional[str] = None
    #: §12.7zvv: the financial institution this row belongs to (the
    #: stamped FK — the identified account's institution, else the import
    #: label's institution); null for manual rows until bound/backfilled.
    financial_institution_id: Optional[int] = None
    #: §12.7zxs: the row's audit timestamp (the model's ``created_at``) —
    #: the Banking grid's Recorded column.
    created_at: datetime
    #: §12.7zvv: the last-edit timestamp (the grid's Audit column —
    #: "Imported … · edited …"); null until the row is first edited.
    updated_at: Optional[datetime] = None
    #: §12.7zzz14: the row's WORLD — the tab membership the grid's view
    #: tabs filter on (``Incomes``/``Payments``/``Loans``/``Mortgages``/
    #: ``Refunds``/``Transfers``). Computed SERVER-SIDE through
    #: :func:`api.pipeline.classify.world_for` (the structural-first
    #: precedence: loan bucket → pair link → account kind → the card
    #: family split → the pre-pairing transfer gate → the legacy category
    #: names → the sign split) — the backend is the ONE source, the grid
    #: reads it instead of re-deriving client-side.
    destination: Optional[str] = None


class IncomeAllocationEntry(BaseModel):
    """One gross-to-net allocation slice on a transaction (§5.1/R1)."""

    model_config = ConfigDict(extra="forbid")

    #: Member of the ``kv_state["income_allocations"]`` vocabulary.
    allocation: str = Field(min_length=1, max_length=80)
    amount: Decimal = Field(gt=Decimal("0"))

    @field_validator("amount", mode="before")
    @classmethod
    def _validate_amount(cls, value: object) -> Decimal:
        parsed = _strict_decimal(value, "amount")
        if parsed == Decimal("0.00"):
            raise ValueError("Allocation amount must not be zero")
        return parsed

    @field_validator("allocation")
    @classmethod
    def _strip_allocation(cls, value: str) -> str:
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("Allocation name must not be empty")
        return trimmed


class IncomeAllocationResponse(BaseModel):
    """One persisted allocation slice (waterfall/report surfaces)."""

    allocation: str
    amount: Decimal


# ---------------------------------------------------------------------------
# CSV bank imports and merchant rules
# ---------------------------------------------------------------------------

#: Hard bounds so a pasted/uploaded statement cannot exhaust the request or DB.
MAX_IMPORT_CSV_CHARS = 2_000_000
MAX_IMPORT_ROWS = 5000


class ImportMapping(BaseModel):
    """CSV header names for each logical column; ``None`` disables a column."""

    model_config = ConfigDict(extra="forbid")

    date: Optional[str] = None
    description: Optional[str] = None
    amount: Optional[str] = None
    debit: Optional[str] = None
    credit: Optional[str] = None
    category: Optional[str] = None

    @field_validator("date", "description", "amount", "debit", "credit", "category")
    @classmethod
    def _strip_optional(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None


class ImportPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    csv_text: str = Field(min_length=1, max_length=MAX_IMPORT_CSV_CHARS)
    #: The import's account label — up to ``Account.label``'s 120 (a combined
    #: multi-account statement's label can legitimately run long).
    account: str = Field(default="", max_length=120)
    mapping: Optional[ImportMapping] = None

    @field_validator("account")
    @classmethod
    def _strip_account(cls, value: str) -> str:
        return value.strip()


class ImportPreviewRow(BaseModel):
    line: int
    date: str
    description: str
    amount: str
    category: Optional[str] = None
    category_source: Literal["bank", "mapped", "new", "rule", "fallback"]
    #: The bank statement's own category label (trimmed) when the CSV mapped
    #: a category column and the cell was non-empty; ``None`` otherwise. The
    #: UI groups "new" rows by this value to offer create/map decisions.
    bank_category: Optional[str] = None
    #: §12.7zs: the bucket the derive stage would tag the row with (the
    #: matched account's kind → sign, else the category's own bucket);
    #: null when nothing identifies a bucket.
    bucket: Optional[str] = None
    #: §12.7zs: the transfer leg the derive stage would stamp (``outflow``
    #: / ``inflow`` for a completed pair leg, ``transfer`` for an unpaired
    #: transfer leg); null for non-transfer rows.
    leg: Optional[Literal["outflow", "inflow", "transfer"]] = None
    #: The partner line of this row's transfer pair (both legs carry each
    #: other's line); null for unpaired rows.
    leg_partner_line: Optional[int] = None
    #: §12.7zu: the income source the derive stage would bind the row to
    #: (a positive non-transfer row whose family label matches an existing
    #: source); null = Unassigned. A DUPLICATE row echoes the original
    #: committed row's source (the duplicate-echo gap) — the preview shows
    #: what the commit did, before the user processes anything.
    source_id: Optional[int] = None
    #: §12.7zzz: the per-cell FLAG map for the STAGED table — each flag
    #: answers "what is missing, and what fixes it" (``account`` /
    #: ``category`` / ``bucket`` / ``leg`` / ``source`` → the human fix
    #: wording). Derived from the same values that fill the cells, so a
    #: flag can never contradict a value.
    flags: Dict[str, str] = {}
    duplicate: bool
    errors: List[str]


class ImportPreviewResponse(BaseModel):
    columns: List[str]
    mapping: ImportMapping
    rows: List[ImportPreviewRow]
    warnings: List[str]
    total_rows: int
    valid_rows: int
    duplicate_rows: int
    invalid_rows: int
    #: Clean (non-error, non-duplicate) rows whose category is a *proposed
    #: new* one; these need a create-or-map decision before committing.
    new_category_rows: int = 0
    #: S1 (CSV analogue of the statement path's account_matches): the
    #: existing accounts row the preview's account label matches by the
    #: deterministic D11 rule (normalized account number when the label
    #: carries 4+ digits, else institution+label). ``None`` when the label
    #: matches nothing — the review UI then offers select-existing or
    #: create-new instead of silently committing unbound.
    account_match: Optional[AccountResponse] = None


class ImportCommitRow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    line: int = Field(ge=1)
    date: date
    description: str = Field(min_length=1, max_length=300)
    amount: Decimal
    category: str = Field(min_length=1, max_length=80)
    subcategory: str = Field(default="", max_length=120)
    notes: str = Field(default="", max_length=2000)
    #: §12.7zo: the income source the review UI selected for this row
    #: (bulk-applied during the import review). Written straight onto the
    #: committed transaction's ``source_id`` so the deposit lands bound —
    #: no post-commit bind round-trip. ``None`` leaves the row
    #: ``Unassigned``; the commit validates the source exists.
    source_id: Optional[int] = None
    #: §12.7zp: the existing accounts row THIS row belongs to (the Edit
    #: Selected dialog's per-row re-link). When set it wins over the
    #: request-level ``account_id`` bind and drives the row's bucket
    #: derivation; ``None`` falls back to the request-level bind (the
    #: commit validates the id exists).
    account_id: Optional[int] = None
    #: §12.7zr: the row-level transfer-leg override (the Edit Selected
    #: dialog's Leg select). When set it WINS over the plan's auto-pair
    #: stamp — the pairing math still runs (the Transfer row still forms
    #: from the pair); the explicit leg decides this row's stamped
    #: direction. ``None`` = the plan's derived leg applies.
    leg: Optional[Literal["outflow", "inflow", "transfer"]] = None
    #: §12.7zzz16: the row-level bucket override (the dialogs' Bucket
    #: select). When set it WINS over the derive stage's sign/kind
    #: derivation — the plan's bucket pre-computation AND the commit's
    #: stamp both read it. ``None`` = the derived bucket applies.
    bucket: Optional[Literal["deposit", "payment", "loan"]] = None

    @field_validator("amount", mode="before")
    @classmethod
    def _validate_amount(cls, value: object) -> Decimal:
        parsed = _strict_decimal(value, "amount")
        if parsed == Decimal("0.00"):
            raise ValueError("Imported transaction amount must not be zero")
        return parsed

    @field_validator("description", "category", "subcategory", "notes")
    @classmethod
    def _strip_text(cls, value: str) -> str:
        return value.strip()


class ImportCommitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: Up to ``Account.label``'s 120 (a combined multi-account statement's
    #: label can legitimately run long).
    account: str = Field(default="", max_length=120)
    #: S1 binding: the accounts row the committed rows belong to; null
    #: leaves the rows unbound (backfilled later from Banking settings).
    #: §12.7zp: a row-level ``account_id`` (the Edit Selected dialog's
    #: re-link) wins over this bind for that row alone.
    account_id: Optional[int] = None
    filename: str = Field(default="", max_length=200)
    #: Transaction source label; defaults to ``"CSV Import"`` for the CSV
    #: importer. The bank-statement document path overrides it with
    #: ``"Statement Import"`` so the report grids can tell the two apart.
    source: str = Field(default="CSV Import", max_length=40)
    rows: List[ImportCommitRow] = Field(min_length=1, max_length=MAX_IMPORT_ROWS)

    @field_validator("account", "filename", "source")
    @classmethod
    def _strip_text(cls, value: str) -> str:
        return value.strip()


class ImportCommitResult(BaseModel):
    imported: int
    skipped_duplicates: int
    transaction_ids: List[int]
    skipped_lines: List[int]
    #: Batch grouping the committed rows (null when nothing was inserted).
    batch_id: Optional[int] = None
    #: S2: transfer rows created by this commit (paired legs linked via
    #: ``Transaction.transfer_pair_id``).
    transfers_created: int = 0


class ProcessedRow(BaseModel):
    """§12.7zp: one row as the PROCESSING stage would commit it.

    The dry-run plan row — every derivation the commit will apply (bucket,
    account, transfer pairing) computed by the SAME functions the commit
    uses, so the processed review grid shows the final shape before the
    user commits. ``line`` aligns with the preview row's line number.
    """

    line: int
    date: str
    description: str
    amount: str
    #: The resolved category (override when set, else the preview's
    #: suggestion); null when no category could be derived.
    category: Optional[str] = None
    #: The category-suggestion source (same vocabulary as preview rows).
    category_source: str
    #: §12.7zo: the bucket the commit will tag the transaction with
    #: (account kind → generic label → category bucket); null = untagged.
    bucket: Optional[str] = None
    #: The accounts row the transaction binds to — the row-level re-link
    #: when set, else the request-level bind; null = unbound.
    account_id: Optional[int] = None
    #: The accounts row the transaction binds to, resolved for display.
    account: Optional[AccountResponse] = None
    #: The review-selected income source (null = unassigned).
    source_id: Optional[int] = None
    #: §12.7zu: the source's NAME for display (null when unassigned) —
    #: the derived source (the family-label match) or the review pick.
    source_name: Optional[str] = None
    #: §12.7zp transfer legs: ``"outflow"``, ``"inflow"`` when the row is
    #: one half of a completed transfer pair, ``"transfer"`` when it is an
    #: unpaired transfer leg (the commit stamps it, the Banking backfill
    #: completes it later), null for non-transfer rows.
    leg: Optional[Literal["outflow", "inflow", "transfer"]] = None
    #: §12.7zr: whether ``leg`` is the USER's explicit override (the Edit
    #: Selected dialog) rather than the plan's pairing stamp — the
    #: cross-group pairing pass keeps a seeded leg instead of re-stamping
    #: it. Internal bookkeeping; excluded from the response payload.
    leg_seeded: bool = Field(default=False, exclude=True)
    #: The partner line of this row's transfer pair (both legs carry each
    #: other's line); null for unpaired rows.
    leg_partner_line: Optional[int] = None
    #: The row is already recorded (dedupe hash) — the commit skips it.
    duplicate: bool = False
    #: Validation errors the commit would raise on this row (empty = the
    #: row commits cleanly).
    errors: List[str] = []


class ProcessedInputRow(BaseModel):
    """One reviewed row going INTO the processing stage (dry run)."""

    model_config = ConfigDict(extra="forbid")

    line: int = Field(ge=1)
    date: date
    description: str = Field(min_length=1, max_length=300)
    amount: Decimal
    category: str = Field(min_length=1, max_length=80)
    category_source: Literal["bank", "mapped", "new", "rule", "fallback"] = (
        "fallback"
    )
    source_id: Optional[int] = None
    #: The row-level account re-link (Edit Selected dialog); None = the
    #: request-level bind applies.
    account_id: Optional[int] = None
    #: §12.7zr: the row-level transfer-leg override (Edit Selected
    #: dialog); None = the plan's auto-pair derivation applies.
    leg: Optional[Literal["outflow", "inflow", "transfer"]] = None
    #: §12.7zzz16: the row-level bucket override (the edit dialogs' Bucket
    #: select); None = the derive stage's sign/kind derivation applies.
    bucket: Optional[Literal["deposit", "payment", "loan"]] = None

    @field_validator("amount", mode="before")
    @classmethod
    def _validate_amount(cls, value: object) -> Decimal:
        parsed = _strict_decimal(value, "amount")
        if parsed == Decimal("0.00"):
            raise ValueError("Imported transaction amount must not be zero")
        return parsed

    @field_validator("description", "category", mode="before")
    @classmethod
    def _strip_text(cls, value: str) -> str:
        return value.strip()


class ImportProcessRequest(BaseModel):
    """§12.7zp: the processing request — the reviewed rows + their binds."""

    model_config = ConfigDict(extra="forbid")

    #: Up to ``Account.label``'s 120 (a combined multi-account statement's
    #: label can legitimately run long).
    account: str = Field(default="", max_length=120)
    #: The request-level bind (the preview's account match); per-row
    #: ``account_id`` overrides win where set.
    account_id: Optional[int] = None
    rows: List[ProcessedInputRow] = Field(min_length=1, max_length=MAX_IMPORT_ROWS)
    #: §12.7zv: run the AI/regex enrichment half (the category-gate
    #: suggestions) alongside the plan. The commit's own path never
    #: enriches — the dry run may call the gate so the review grid can
    #: show the proposed pairings before the user accepts them.
    enrich: bool = True

    @field_validator("account")
    @classmethod
    def _strip_account(cls, value: str) -> str:
        return value.strip()


class ImportProcessResponse(BaseModel):
    """The processing result — one planned row per input row."""

    rows: List[ProcessedRow]
    #: Rows the commit would insert (not duplicates, no errors).
    importable: int
    #: Rows already recorded (dedupe-skipped).
    duplicates: int
    #: Completed transfer pairs the commit would create.
    transfers_created: int
    #: Warnings for the review UI (a row the commit would reject, the
    #: account-less import note, …).
    warnings: List[str] = []
    #: §12.7zv: the AI/regex enrichment half — the proposed category +
    #: merchant-rule pairings for the plan's UNRULLED rows (the same
    #: validated gate the rules-suggest endpoint runs). Empty on a
    #: fail-safe error or ``enrich=False``.
    suggestions: List[AiCategorySuggestion] = []
    #: The fail-safe error string when the enrichment LLM call failed
    #: (empty otherwise; the UI degrades to the manual create/map path).
    suggest_error: str = ""


class ImportBatchResponse(BaseModel):
    """Read-only import-history row; money-free, timestamps ISO."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    created_at: datetime
    source_kind: str
    filename: str
    account: str
    source_label: str
    transaction_count: int
    reverted_at: Optional[datetime] = None
    #: How many of this batch's rows are still unbound (no ``account_id``).
    #: The Banking-settings bind-batch card offers a bulk bind for exactly
    #: these rows; 0 for reverted batches (their rows are gone).
    unbound_count: int = 0
    #: §12.7zh: the document_imports audit row this batch came from (null
    #: for the standalone CSV path) — the history tab's join key.
    document_import_id: Optional[int] = None


class ImportBatchRevertResponse(BaseModel):
    batch_id: int
    #: Number of transactions deleted by the revert.
    reverted: int


class ImportBatchPurgeResult(BaseModel):
    """Result of ``POST /api/imports/batches/purge`` — the history cleanup."""

    #: How many reverted (already-undone) batch rows were removed.
    purged: int


class BankCategoryAlias(BaseModel):
    """One persisted bank-label → app-category mapping (KVState-backed)."""

    model_config = ConfigDict(extra="forbid")

    key: str
    bank_category: str
    category: str


class BankCategoryAliasCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bank_category: str = Field(min_length=1, max_length=120)
    category: str = Field(min_length=1, max_length=80)

    @field_validator("bank_category", "category")
    @classmethod
    def _strip_text(cls, value: str) -> str:
        return value.strip()


class ImportAliasesResponse(BaseModel):
    aliases: List[BankCategoryAlias]


class MerchantRuleCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pattern: str = Field(min_length=1, max_length=120)
    category: str = Field(min_length=1, max_length=80)
    priority: int = Field(default=0, ge=-1000, le=1000)

    @field_validator("pattern", "category")
    @classmethod
    def _strip_text(cls, value: str) -> str:
        return value.strip()


class MerchantRuleUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pattern: Optional[str] = Field(default=None, min_length=1, max_length=120)
    category: Optional[str] = Field(default=None, min_length=1, max_length=80)
    priority: Optional[int] = Field(default=None, ge=-1000, le=1000)

    @field_validator("pattern", "category")
    @classmethod
    def _strip_optional(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None


class MerchantRuleResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    pattern: str
    category: str
    priority: int
    created_at: datetime
    updated_at: datetime


class RerunRuleEngineResult(BaseModel):
    """POST /api/imports/rules/rerun — the engine re-applied (§12.7y)."""

    model_config = ConfigDict(extra="forbid")

    #: Rows whose category the rule engine changed.
    updated: int = 0
    #: Rows the engine left alone (a deliberate manual/override/fallback
    #: category, or no rule matched).
    skipped: int = 0
    #: How many rules the run evaluated.
    rules_evaluated: int = 0
    #: Human-readable summary for the UI.
    message: str = ""


# ---------------------------------------------------------------------------
# §12.7y-next: the AI-proposes-a-category-and-rule approval flow
# ---------------------------------------------------------------------------


class AiCategorySuggestion(BaseModel):
    """Canonical item: one validated AI proposal — a rule pattern → a category (§12.7y-next, §12.7zw).

    The service validates every field before surfacing it: ``pattern`` must
    be a substring of at least one unruled description in the family it was
    proposed for (the model never invents a token); ``category`` must exist
    OR ``create_category`` must be true (a brand-new category the accept
    path creates). ``is_income`` is derived from the family's row sign, so
    the UI can pre-fill the create/map decision. The field descriptions
    document the contract for the API consumer (the gate's own
    ``CategorySuggestion`` carries them for the LLM).
    """

    model_config = ConfigDict(extra="forbid")

    #: The rule pattern to seed (normalized lowercase, substring match).
    pattern: str = Field(
        min_length=1,
        max_length=120,
        description=(
            "The rule pattern to seed (normalized lowercase, substring "
            "match against the family's descriptions)."
        ),
    )
    #: The target category name (existing, or new when create_category).
    category: str = Field(
        min_length=1,
        max_length=80,
        description="The target category name (existing, or new when create_category).",
    )
    #: True when the category does not exist yet — the accept path creates it.
    create_category: bool = Field(
        default=False,
        description="True when the category does not exist yet — the accept path creates it.",
    )
    #: The family's sign: true = deposits (money in), false = spend.
    is_income: bool = Field(
        default=False,
        description="The family's sign: true = deposits (money in), false = spend.",
    )
    #: The descriptions the proposal was built from (the UI shows them as
    #: examples the user approves against).
    examples: List[str] = Field(
        default_factory=list,
        description=(
            "The descriptions the proposal was built from (the UI shows "
            "them as examples the user approves against)."
        ),
    )
    #: One short sentence the AI gives for the pairing.
    reason: str = Field(
        default="",
        description="One short sentence the AI gives for the pairing.",
    )

    @field_validator("pattern", "category", "reason")
    @classmethod
    def _strip_text(cls, value: str) -> str:
        return value.strip()


class StatementSuggestionRow(BaseModel):
    """One statement row in the suggest request (§12.7zh-next).

    The statements-pipeline variant of the suggest payload: the review UI's
    statement rows (date/description/amount) PLUS the user's per-row
    category choice — a non-empty ``category`` arrives as a bank-provided
    category, which the rule chain treats exactly like a CSV's Category
    column (it outranks the merchant rules and the sign fallback, so a
    per-row fix sticks and the row is NOT unruled).
    """

    model_config = ConfigDict(extra="forbid")

    date: str = ""
    description: str = ""
    #: Signed decimal string; negative = debit.
    amount: str = ""
    #: The user's per-row category choice ("" = let the chain decide).
    category: str = ""

    @field_validator("date", "description", "amount", "category")
    @classmethod
    def _none_to_empty(cls, value: object) -> object:
        """Coerce a JSON null (or non-string cell) to the empty string."""
        return "" if value is None else value


class AiCategorySuggestionRequest(BaseModel):
    """POST /api/imports/rules/suggest — the propose request (§12.7y-next).

    Carries the preview's unruled rows (the family sources) so the gate has
    the deterministic context the model needs; the service re-derives the
    families itself (the payload is advisory, the DB is authoritative).
    ``account``/``csv_text``/``mapping`` mirror the preview request so the
    same file can be re-parsed; the rows drive the proposal. The statements
    pipeline (PDF) sends ``rows`` instead of ``csv_text`` (§12.7zh-next) —
    exactly one of the two must be present.
    """

    model_config = ConfigDict(extra="forbid")

    #: The CSV text whose rows are being reviewed (re-parsed server-side).
    csv_text: str = Field(default="", max_length=MAX_IMPORT_CSV_CHARS)
    #: The statements pipeline's rows (the review UI's statement rows +
    #: per-row category choices); replaces ``csv_text`` for PDF imports.
    rows: List[StatementSuggestionRow] = Field(
        default_factory=list, max_length=MAX_IMPORT_ROWS
    )
    #: The account label the rows belong to (fingerprint context only) —
    #: up to ``Account.label``'s 120 (a combined multi-account statement's
    #: label can legitimately run long).
    account: str = Field(default="", max_length=120)
    #: Optional explicit column mapping (same shape as the preview's).
    mapping: Optional[ImportMapping] = None

    @field_validator("account")
    @classmethod
    def _strip_account(cls, value: str) -> str:
        return value.strip()

    @model_validator(mode="after")
    def _require_one_source(self) -> AiCategorySuggestionRequest:
        """Exactly one of ``csv_text`` / ``rows`` must carry the rows."""
        if bool(self.csv_text.strip()) == bool(self.rows):
            raise ValueError(
                "provide either csv_text or rows (exactly one source)"
            )
        return self


class AiCategorySuggestionResponse(BaseModel):
    """POST /api/imports/rules/suggest — the validated proposals."""

    model_config = ConfigDict(extra="forbid")

    #: The proposals the AI returned (validated; empty on a fail-safe error).
    suggestions: List[AiCategorySuggestion]
    #: The fail-safe error string when the LLM call failed (empty otherwise).
    #: The UI degrades to the manual create/map path — never an exception.
    error: str = ""


class CategorySuggestionAcceptRequest(BaseModel):
    """POST /api/imports/rules/suggestions/accept — the approve (§12.7y-next).

    Seeds one proposal: creates the category when ``create_category`` is
    true (ignoring a duplicate-name collision), then the merchant rule. The
    rule target must exist by the time the rule is written (the category is
    created first). Returns what was created so the UI can refresh.
    """

    model_config = ConfigDict(extra="forbid")

    patterns: Sequence[str] = Field(min_length=1, max_length=20)
    category: str = Field(min_length=1, max_length=80)
    #: Create the category first when it does not exist yet.
    create_category: bool = False
    #: The family's sign (drives the created category's is_income flag).
    is_income: bool = False

    @field_validator("category")
    @classmethod
    def _strip_category(cls, value: str) -> str:
        return value.strip()


class CategorySuggestionAcceptResult(BaseModel):
    """POST /api/imports/rules/suggestions/accept — what got seeded."""

    model_config = ConfigDict(extra="forbid")

    #: Whether a NEW category was created by this accept.
    category_created: bool = False
    #: The created/verified category name.
    category: str
    #: The seeded merchant rule (null when the pattern already existed —
    #: the rule's absence is not an error: the category is the guarantee).
    rule: Optional[MerchantRuleResponse] = None
    #: Rows the rule engine re-categorized with the new rule (the
    #: catchall/orphan guard contract — same as the full re-run).
    rerun_updated: int = 0


# ---------------------------------------------------------------------------
# Recurring income / payment schedules
# ---------------------------------------------------------------------------

#: Allowed cadence values for recurring schedules.
CADENCE_VALUES = ("monthly", "quarterly", "annual", "one_time")


def _validate_cadence(value: object) -> str:
    if isinstance(value, str):
        cleaned = value.strip()
        if cleaned in CADENCE_VALUES:
            return cleaned
    raise ValueError(
        "Cadence must be one of: " + ", ".join(CADENCE_VALUES)
    )


class RecurringEntryCreate(BaseModel):
    kind: Literal["income", "payment"]
    description: str = Field(min_length=1, max_length=200)
    category: str = Field(min_length=1, max_length=80)
    amount: Decimal
    start_date: date
    duration_months: int = Field(default=0, ge=0, le=600)
    cadence: str = Field(default="monthly")
    notes: str = Field(default="", max_length=2000)
    #: S3 (§5.5/R4): the account this schedule pays into/from; NULL until
    #: bound from Banking settings.
    account_id: Optional[int] = None

    @field_validator("amount", mode="before")
    @classmethod
    def _validate_amount(cls, value: object) -> Decimal:
        parsed = _strict_decimal(value, "amount")
        if parsed <= Decimal("0.00"):
            raise ValueError("Recurring amount must be positive")
        return parsed

    @field_validator("cadence")
    @classmethod
    def _validate_cadence_field(cls, value: str) -> str:
        return _validate_cadence(value)

    @field_validator("description", "category", "notes")
    @classmethod
    def _strip_text(cls, value: str) -> str:
        return value.strip()


class RecurringEntryUpdate(BaseModel):
    kind: Optional[Literal["income", "payment"]] = None
    description: Optional[str] = Field(default=None, min_length=1, max_length=200)
    category: Optional[str] = Field(default=None, min_length=1, max_length=80)
    amount: Optional[Decimal] = None
    start_date: Optional[date] = None
    duration_months: Optional[int] = Field(default=None, ge=0, le=600)
    cadence: Optional[str] = None
    notes: Optional[str] = Field(default=None, max_length=2000)
    #: S3 (§5.5/R4): bind/unbind the schedule's account (``None`` unbinds
    #: when the key is present; omitted leaves the binding untouched).
    account_id: Optional[int] = None

    @field_validator("amount", mode="before")
    @classmethod
    def _validate_amount(cls, value: object) -> Optional[Decimal]:
        if value is None:
            return None
        parsed = _strict_decimal(value, "amount")
        if parsed <= Decimal("0.00"):
            raise ValueError("Recurring amount must be positive")
        return parsed

    @field_validator("cadence")
    @classmethod
    def _validate_cadence_field(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        return _validate_cadence(value)

    @field_validator("description", "category", "notes")
    @classmethod
    def _strip_optional(cls, value: Optional[str]) -> Optional[str]:
        return value.strip() if isinstance(value, str) else value


class RecurringEntryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    kind: Literal["income", "payment"]
    description: str
    category: str
    amount: Decimal
    start_date: date
    duration_months: int
    cadence: str
    notes: str
    #: S3 (§5.5/R4): the account this schedule pays into/from; null until
    #: bound from Banking settings.
    account_id: Optional[int] = None


class RecurringSuggestion(BaseModel):
    """One detected repeating monthly pattern from the transaction history.

    Money is a positive decimal string (payments use the magnitude of their
    negative transaction amounts). ``cadence`` is always ``"monthly"`` — v1
    only detects monthly cadence — and ``existing`` flags a pattern that
    already has a matching recurring schedule (same kind, same normalized
    description, equal amount) so the UI can hide the add button.
    """

    kind: Literal["income", "payment"]
    description: str
    category: str
    amount: Decimal
    start_date: date
    cadence: Literal["monthly"]
    occurrence_count: int
    months_covered: int
    existing: bool


class RecurringSuggestionsResponse(BaseModel):
    """Response wrapper for ``GET /api/tracker/recurring/suggestions``."""

    suggestions: List[RecurringSuggestion]
    window_months: int
    min_occurrences: int


class RecurringScenarioEntry(BaseModel):
    """What-if recurring schedule item that is not persisted."""

    amount: Decimal
    start_date: date
    duration_months: int = Field(default=0, ge=0, le=600)
    cadence: str = Field(default="monthly")

    @field_validator("amount", mode="before")
    @classmethod
    def _validate_amount(cls, value: object) -> Decimal:
        parsed = _strict_decimal(value, "amount")
        if parsed <= Decimal("0.00"):
            raise ValueError("Recurring amount must be positive")
        return parsed

    @field_validator("cadence")
    @classmethod
    def _validate_cadence_field(cls, value: str) -> str:
        return _validate_cadence(value)


class IncomeForecastPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    months: Optional[int] = Field(default=None, ge=1, le=120)
    history_months: Optional[int] = Field(default=None, ge=1, le=60)
    monthly_growth_percent: Optional[Decimal] = None
    recurring_monthly_income: Optional[Decimal] = None
    recurring_entries: Optional[List[RecurringScenarioEntry]] = None
    # Per-category lever amounts (the playground's sliders). When present
    # they replace the schedule/history basis: the projection starts from
    # the sum of the levered amounts every month, before growth.
    monthly_amounts: Optional[Dict[str, Decimal]] = None
    # Baseline basis for the history-average fallback: matches the
    # category-baselines query params so the saved curve and the lever
    # playground seed from the same basis.
    baseline_method: Literal["mean", "median"] = "mean"
    baseline_exclude_outliers: bool = False

    @field_validator("monthly_growth_percent", mode="before")
    @classmethod
    def _validate_growth(cls, value: object) -> Optional[Decimal]:
        if value is None:
            return None
        return _strict_decimal(value, "monthly_growth_percent")

    @field_validator("recurring_monthly_income", mode="before")
    @classmethod
    def _validate_recurring(cls, value: object) -> Optional[Decimal]:
        if value is None:
            return None
        return _strict_decimal(value, "recurring_monthly_income")

    @field_validator("monthly_amounts", mode="before")
    @classmethod
    def _validate_amounts(cls, value: object) -> Optional[Dict[str, Decimal]]:
        if value is None:
            return None
        if not isinstance(value, dict):
            raise ValueError("Monthly amounts must be an object")
        cleaned: Dict[str, Decimal] = {}
        for key, raw in value.items():
            parsed = _strict_decimal(raw, str(key))
            if parsed < Decimal("0.00"):
                raise ValueError(f"{key} must be non-negative")
            cleaned[str(key)] = parsed
        return cleaned


class PaymentForecastPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    months: Optional[int] = Field(default=None, ge=1, le=120)
    history_months: Optional[int] = Field(default=None, ge=1, le=60)
    monthly_inflation_percent: Optional[Decimal] = None
    recurring_monthly_payments: Optional[Decimal] = None
    recurring_entries: Optional[List[RecurringScenarioEntry]] = None
    # Per-category lever amounts (the playground's sliders). When present
    # they replace the schedule/history basis: the projection starts from
    # the sum of the levered amounts every month, before inflation.
    monthly_amounts: Optional[Dict[str, Decimal]] = None
    # Baseline basis for the history-average fallback: matches the
    # category-baselines query params so the saved curve and the lever
    # playground seed from the same basis.
    baseline_method: Literal["mean", "median"] = "mean"
    baseline_exclude_outliers: bool = False

    @field_validator("monthly_inflation_percent", mode="before")
    @classmethod
    def _validate_inflation(cls, value: object) -> Optional[Decimal]:
        if value is None:
            return None
        return _strict_decimal(value, "monthly_inflation_percent")

    @field_validator("recurring_monthly_payments", mode="before")
    @classmethod
    def _validate_recurring(cls, value: object) -> Optional[Decimal]:
        if value is None:
            return None
        return _strict_decimal(value, "recurring_monthly_payments")

    @field_validator("monthly_amounts", mode="before")
    @classmethod
    def _validate_amounts(cls, value: object) -> Optional[Dict[str, Decimal]]:
        if value is None:
            return None
        if not isinstance(value, dict):
            raise ValueError("Monthly amounts must be an object")
        cleaned: Dict[str, Decimal] = {}
        for key, raw in value.items():
            parsed = _strict_decimal(raw, str(key))
            if parsed < Decimal("0.00"):
                raise ValueError(f"{key} must be non-negative")
            cleaned[str(key)] = parsed
        return cleaned


class InvestmentForecastPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    months: Optional[int] = Field(default=None, ge=1, le=120)
    expected_annual_return: Optional[Decimal] = None
    monthly_deposit: Optional[Decimal] = None
    tax_rate: Optional[Decimal] = None
    contribution_months: Optional[int] = Field(default=None, ge=0, le=600)
    dividend_yield: Optional[Decimal] = None
    dividend_tax_rate: Optional[Decimal] = None
    return_convention: Optional[Literal["nominal", "effective"]] = None

    @field_validator(
        "expected_annual_return", "monthly_deposit", "tax_rate",
        "dividend_yield", "dividend_tax_rate", mode="before"
    )
    @classmethod
    def _validate_decimals(cls, value: object) -> Optional[Decimal]:
        if value is None:
            return None
        return _strict_decimal(value, "assumption")


# ---------------------------------------------------------------------------
# Section settings
# ---------------------------------------------------------------------------


class OverallSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    forecast_months: int = Field(default=12, ge=1, le=120)
    savings_target_percent: Decimal = Field(
        default=Decimal("20.00"), ge=Decimal("0"), le=Decimal("100")
    )
    starting_cash: Decimal = Field(default=Decimal("0.00"))
    # Sweep the monthly income−payments surplus into the investment account
    # (compounded at the expected return) instead of leaving it at 0% in the
    # cumulative net cash flow.
    sweep_surplus: bool = False

    @field_validator("savings_target_percent", mode="before")
    @classmethod
    def _validate_target(cls, value: object) -> Decimal:
        return _strict_decimal(value, "savings_target_percent")

    @field_validator("starting_cash", mode="before")
    @classmethod
    def _validate_starting_cash(cls, value: object) -> Decimal:
        return _strict_decimal(value, "starting_cash")


class InvestmentsSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_annual_return: Decimal = Field(
        default=Decimal("0.10"), ge=Decimal("0"), le=Decimal("1")
    )
    monthly_deposit: Decimal = Field(
        default=Decimal("100.00"), ge=Decimal("0")
    )
    tax_rate: Decimal = Field(
        default=Decimal("0.27"), ge=Decimal("0"), le=Decimal("1")
    )
    # Dividend yield compounded annually on the portfolio value, taxed at
    # dividend_tax_rate (income-style) instead of riding on gain × tax_rate.
    dividend_yield: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"), le=Decimal("1"))
    dividend_tax_rate: Decimal = Field(
        default=Decimal("0.15"), ge=Decimal("0"), le=Decimal("1")
    )
    # How expected_annual_return is interpreted:
    #   nominal   — APR compounded monthly (rate/12 per month); the historic
    #               default, matching the ledger scorecard convention.
    #   effective — effective annual rate converted to an equivalent monthly
    #               rate ((1 + r)^(1/12) − 1).
    return_convention: Literal["nominal", "effective"] = "nominal"
    min_order: Decimal = Field(default=Decimal("10.00"), ge=Decimal("0"))
    forecast_months: int = Field(default=12, ge=1, le=120)
    contribution_months: int = Field(default=0, ge=0, le=600)
    splits: Dict[str, Decimal] = Field(
        default_factory=lambda: {
            "core": Decimal("0.65"),
            "radar": Decimal("0.20"),
            "shield": Decimal("0.15"),
            "income": Decimal("0.00"),
        }
    )
    core_weights: Dict[str, Decimal] = Field(
        default_factory=lambda: {
            "VOO": Decimal("0.75"),
            "QQQ": Decimal("0.25"),
        }
    )
    shield_ticker: str = Field(default="SGOV", min_length=1, max_length=16)
    watchlist: List[str] = Field(default_factory=list)
    # Strategy toggles: diversified radar ETF, income sleeve ticker, BEAR
    # buy-the-dip routing, and momentum-based core rotation.
    radar_etf: str = Field(default="", max_length=16)
    income_ticker: str = Field(default="", max_length=16)
    bear_core_dip: bool = False
    core_rotation: bool = False
    rotation_floor: Decimal = Field(
        default=Decimal("0.25"), ge=Decimal("0"), le=Decimal("1")
    )
    #: Slice B (§12.7n): the emergency-reserve floor the investable-cash
    #: advisor protects — the minimum month-end cash kept OUT of the market.
    #: The advisor invests only the surplus above this floor.
    emergency_reserve: Decimal = Field(
        default=Decimal("5000.00"), ge=Decimal("0")
    )

    @field_validator("emergency_reserve", mode="before")
    @classmethod
    def _validate_emergency_reserve(cls, value: object) -> Decimal:
        return _strict_decimal(value, "emergency_reserve")

    @field_validator("expected_annual_return", mode="before")
    @classmethod
    def _validate_return(cls, value: object) -> Decimal:
        return _strict_decimal(value, "expected_annual_return")

    @field_validator("monthly_deposit", mode="before")
    @classmethod
    def _validate_deposit(cls, value: object) -> Decimal:
        return _strict_decimal(value, "monthly_deposit")

    @field_validator("tax_rate", mode="before")
    @classmethod
    def _validate_tax_rate(cls, value: object) -> Decimal:
        return _strict_decimal(value, "tax_rate")

    @field_validator("dividend_yield", mode="before")
    @classmethod
    def _validate_dividend_yield(cls, value: object) -> Decimal:
        return _strict_decimal(value, "dividend_yield")

    @field_validator("dividend_tax_rate", mode="before")
    @classmethod
    def _validate_dividend_tax_rate(cls, value: object) -> Decimal:
        return _strict_decimal(value, "dividend_tax_rate")

    @field_validator("min_order", mode="before")
    @classmethod
    def _validate_min_order(cls, value: object) -> Decimal:
        return _strict_decimal(value, "min_order")

    @field_validator("splits", mode="before")
    @classmethod
    def _validate_splits(cls, value: object) -> Dict[str, Decimal]:
        if not isinstance(value, dict):
            raise ValueError("Splits must be a mapping of engine to weight")
        cleaned: Dict[str, Decimal] = {}
        allowed = {"core", "radar", "shield", "income"}
        for raw_key, raw_weight in value.items():
            key = str(raw_key).strip().lower()
            if key not in allowed:
                raise ValueError(f"Unknown engine split: {raw_key}")
            weight = _strict_decimal(raw_weight, f"splits.{key}")
            if weight < Decimal("0"):
                raise ValueError("Engine split weights must be non-negative")
            cleaned[key] = weight
        missing = allowed - set(cleaned.keys())
        if missing:
            raise ValueError(
                "Splits must define core, radar, shield and income weights"
            )
        total = sum(cleaned.values(), Decimal("0"))
        if abs(total - Decimal("1")) > Decimal("0.0001"):
            raise ValueError("Engine split weights must sum to 1.0")
        return cleaned

    @field_validator("core_weights", mode="before")
    @classmethod
    def _validate_core_weights(cls, value: object) -> Dict[str, Decimal]:
        if not isinstance(value, dict) or not value:
            raise ValueError("core_weights must not be empty")
        cleaned: Dict[str, Decimal] = {}
        total = Decimal("0")
        for raw_ticker, raw_weight in value.items():
            ticker = str(raw_ticker).strip().upper()
            if not ticker:
                raise ValueError("Ticker symbols must not be empty")
            if ticker in cleaned:
                raise ValueError(f"Duplicate core weight ticker: {ticker}")
            weight = _strict_decimal(raw_weight, f"core_weights.{ticker}")
            if weight < Decimal("0"):
                raise ValueError("Core weights must be non-negative")
            cleaned[ticker] = weight
            total += weight
        if abs(total - Decimal("1")) > Decimal("0.0001"):
            raise ValueError("Core weights must sum to 1.0")
        return cleaned

    @field_validator("shield_ticker", mode="before")
    @classmethod
    def _validate_shield_ticker(cls, value: object) -> str:
        ticker = str(value).strip().upper()
        if not ticker:
            raise ValueError("Shield ticker must not be empty")
        if len(ticker) > 16 or not all(
            char.isalnum() or char in ".-" for char in ticker
        ):
            raise ValueError("Shield ticker contains invalid characters")
        return ticker

    @field_validator("watchlist", mode="before")
    @classmethod
    def _validate_watchlist(cls, value: object) -> List[str]:
        if value is None:
            return []
        if isinstance(value, str):
            items = value.split(",")
        elif isinstance(value, list):
            items = value
        else:
            raise ValueError("Watchlist must be a list of tickers")
        cleaned: List[str] = []
        for item in items:
            ticker = str(item).strip().upper()
            if not ticker:
                continue
            if len(ticker) > 16 or not all(
                char.isalnum() or char in ".-" for char in ticker
            ):
                raise ValueError(f"Invalid watchlist ticker: {ticker}")
            if ticker not in cleaned:
                cleaned.append(ticker)
        if len(cleaned) > 100:
            raise ValueError("Watchlist cannot contain more than 100 tickers")
        return cleaned

    @field_validator("radar_etf", "income_ticker", mode="before")
    @classmethod
    def _validate_optional_ticker(cls, value: object) -> str:
        if value is None:
            return ""
        ticker = str(value).strip().upper()
        if not ticker:
            return ""
        if len(ticker) > 16 or not all(
            char.isalnum() or char in ".-" for char in ticker
        ):
            raise ValueError(f"Invalid ticker: {ticker}")
        return ticker

    @field_validator("rotation_floor", mode="before")
    @classmethod
    def _validate_rotation_floor(cls, value: object) -> Decimal:
        return _strict_decimal(value, "rotation_floor")


class IncomesSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    forecast_months: int = Field(default=12, ge=1, le=120)
    history_months: int = Field(default=6, ge=1, le=60)
    monthly_growth_percent: Decimal = Field(
        default=Decimal("0.00"), ge=Decimal("-100"), le=Decimal("100")
    )
    recurring_monthly_income: Decimal = Field(
        default=Decimal("0.00"), ge=Decimal("0")
    )

    @field_validator("monthly_growth_percent", mode="before")
    @classmethod
    def _validate_growth(cls, value: object) -> Decimal:
        return _strict_decimal(value, "monthly_growth_percent")

    @field_validator("recurring_monthly_income", mode="before")
    @classmethod
    def _validate_recurring(cls, value: object) -> Decimal:
        return _strict_decimal(value, "recurring_monthly_income")


class PaymentsSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    forecast_months: int = Field(default=12, ge=1, le=120)
    history_months: int = Field(default=6, ge=1, le=60)
    monthly_inflation_percent: Decimal = Field(
        default=Decimal("0.00"), ge=Decimal("-100"), le=Decimal("100")
    )
    recurring_monthly_payments: Decimal = Field(
        default=Decimal("0.00"), ge=Decimal("0")
    )
    #: §11.8: monthly budget targets per payment category (category name →
    #: non-negative decimal target). Empty by default; stored in the section
    #: settings JSON (no migration). Compared against trailing-month actual
    #: spend by ``GET /api/payments/budget-status``.
    budget_targets: Dict[str, Decimal] = Field(default_factory=dict)

    @field_validator("monthly_inflation_percent", mode="before")
    @classmethod
    def _validate_inflation(cls, value: object) -> Decimal:
        return _strict_decimal(value, "monthly_inflation_percent")

    @field_validator("recurring_monthly_payments", mode="before")
    @classmethod
    def _validate_recurring(cls, value: object) -> Decimal:
        return _strict_decimal(value, "recurring_monthly_payments")

    @field_validator("budget_targets", mode="before")
    @classmethod
    def _validate_budget_targets(cls, value: object) -> Dict[str, Decimal]:
        if value is None:
            return {}
        if not isinstance(value, dict):
            raise ValueError("budget_targets must be a JSON object")
        cleaned: Dict[str, Decimal] = {}
        for raw_key, raw_value in value.items():
            key = str(raw_key).strip()
            if not key:
                raise ValueError("budget_targets keys must be non-empty")
            if key in cleaned:
                raise ValueError(f"duplicate budget target for '{key}'")
            cleaned[key] = _strict_decimal(raw_value, f"budget_targets.{key}")
        return cleaned

    @field_validator("budget_targets")
    @classmethod
    def _check_budget_targets_non_negative(
        cls, value: Dict[str, Decimal]
    ) -> Dict[str, Decimal]:
        for key, target in value.items():
            if target < Decimal("0"):
                raise ValueError(f"budget target for '{key}' must be >= 0")
        return value


# ---------------------------------------------------------------------------
# Overall section
# ---------------------------------------------------------------------------


class MonthlyCashFlowPoint(BaseModel):
    month: str
    income: Decimal
    payments: Decimal
    net: Decimal


class OverallReportResponse(BaseModel):
    period_start: datetime
    period_end: datetime
    total_income: Decimal
    total_payments: Decimal
    net_cash_flow: Decimal
    total_resources: Decimal
    free_cash_flow: Decimal
    savings_rate: Decimal
    health_score: int
    savings_target_percent: Decimal
    investment_value: Decimal
    investment_principal: Decimal
    investment_unrealized: Decimal
    investment_tax_escrow: Decimal
    safe_to_pocket: Decimal
    investment_contributions: Decimal
    investment_payouts: Decimal
    net_worth: Decimal
    #: §12.7zh: the recorded bank cash (every asset account's stored
    #: balance) — the cash side the net worth headline was missing.
    cash_balance: Decimal
    #: ``net_worth + cash_balance`` — the headline that includes real money.
    net_worth_incl_cash: Decimal
    child_support_paid: Decimal
    mortgage_paid: Decimal
    income_by_category: Dict[str, Decimal]
    income_percentages: Dict[str, Decimal]
    payments_by_category: Dict[str, Decimal]
    payment_percentages: Dict[str, Decimal]
    monthly_cash_flow: List[MonthlyCashFlowPoint]
    recent_ledger: List[LedgerEntryView]
    scorecard_verdict: str
    scorecard_exit_signal: Optional[str] = None
    mode: Literal["paper", "live", "off"]
    paused: bool
    price_warnings: List[str]


class OverallForecastPoint(BaseModel):
    month: str
    projected_income: Decimal
    projected_payments: Decimal
    projected_net_cash_flow: Decimal
    cumulative_net_cash_flow: Decimal
    projected_cash_balance: Decimal
    projected_investment_value: Decimal
    projected_tax_escrow: Decimal
    projected_net_worth: Decimal


class OverallForecastResponse(BaseModel):
    assumptions: OverallSettings
    starting_investment_value: Decimal
    starting_net_worth: Decimal
    starting_cash: Decimal
    lowest_cash_month: Optional[str] = None
    lowest_cash_balance: Decimal
    swept_surplus_total: Decimal
    points: List[OverallForecastPoint]


class CashFlowCalendarEntry(BaseModel):
    """One scheduled recurring occurrence with its running cash balance.

    ``amount`` is the signed delta applied to the balance (income positive,
    payments negative) so the grid stays additive; ``balance_after`` is the
    running balance after applying it.
    """

    date: date
    kind: Literal["income", "payment"]
    description: str
    category: str
    amount: Decimal
    balance_after: Decimal


class CashFlowCalendarResponse(BaseModel):
    """Response for ``GET /api/overall/cash-flow-calendar``."""

    starting_cash: Decimal
    months: int
    entries: List[CashFlowCalendarEntry]
    ending_balance: Decimal
    lowest_balance: Decimal
    lowest_balance_date: Optional[date] = None
    assumptions: str


# ---------------------------------------------------------------------------
# Investments section
# ---------------------------------------------------------------------------


class InvestmentForecastPoint(BaseModel):
    month: str
    contributions: Decimal
    swept_surplus: Decimal
    projected_dividends: Decimal
    projected_value: Decimal
    projected_gain: Decimal
    projected_tax_escrow: Decimal
    after_tax_value: Decimal


class InvestmentsForecastResponse(BaseModel):
    assumptions: InvestmentsSettings
    starting_value: Decimal
    starting_principal: Decimal
    swept_surplus_total: Decimal
    dividend_total: Decimal
    points: List[InvestmentForecastPoint]


class GoalSolveRequest(BaseModel):
    """
    Inverse-forecast query: solve one unknown against the saved plan.

    Exactly one of ``target_value``, ``target_deposit`` or ``target_return``
    is the *unknown being solved*. ``target_value`` doubles as the companion
    goal for the deposit/return solves (they need a value to reach); the
    value solve uses it as the target itself. ``horizon_months`` and
    ``target_date`` are alternatives (both optional; ``horizon_months`` wins
    when both are present).
    """

    model_config = ConfigDict(extra="forbid")

    target_value: Optional[Decimal] = None
    target_deposit: Optional[Decimal] = None
    target_return: Optional[Decimal] = None
    horizon_months: Optional[int] = Field(default=None, ge=1, le=120)
    target_date: Optional[date] = None

    @field_validator("target_value", "target_deposit", mode="before")
    @classmethod
    def _validate_non_negative(cls, value: object) -> Optional[Decimal]:
        if value is None:
            return None
        parsed = _strict_decimal(value, "target")
        if parsed < Decimal("0.00"):
            raise ValueError("Target must be non-negative")
        return parsed

    @field_validator("target_return", mode="before")
    @classmethod
    def _validate_return(cls, value: object) -> Optional[Decimal]:
        if value is None:
            return None
        parsed = _strict_decimal(value, "target_return")
        if parsed < Decimal("0.00") or parsed > Decimal("1"):
            raise ValueError("Target return must be between 0 and 1")
        return parsed


class GoalSolveResponse(BaseModel):
    assumptions: InvestmentsSettings
    starting_value: Decimal
    solved_deposit: Optional[Decimal] = None
    solved_return: Optional[Decimal] = None
    months_to_goal: Optional[int] = None
    month_label: Optional[str] = None
    achieved_value: Optional[Decimal] = None
    detail: str


class ForecastScenarioPoint(BaseModel):
    """One month on a scenario curve.

    ``value`` is the section's plotted metric (portfolio value, net worth,
    income, payments), already resolved by the service so the chart never
    has to guess which section-specific field to read.
    """

    month: str
    value: Decimal


class ForecastScenarioSeries(BaseModel):
    """One projection curve for the scenario-comparison chart."""

    key: str
    label: str
    expected_annual_return: Decimal
    points: List[ForecastScenarioPoint]


class ForecastScenariosResponse(BaseModel):
    assumptions: InvestmentsSettings
    starting_value: Decimal
    starting_principal: Decimal
    horizon_months: int
    scenarios: List[ForecastScenarioSeries]


class TaxYearSummary(BaseModel):
    """Realized tax activity for one calendar year."""

    year: int
    realized_pnl: Decimal
    dividends: Decimal
    net_taxable: Decimal
    estimated_tax: Decimal
    payouts: Decimal


class TaxQuarterSummary(BaseModel):
    """Estimated tax for one quarter of the current tax year."""

    year: int
    quarter: int
    due_date: str
    net_taxable: Decimal
    estimated_tax: Decimal


class TaxWashLockView(BaseModel):
    """A wash-sale lockout with remaining days relative to today."""

    ticker: str
    unlock_date: str
    days_remaining: int
    active: bool


class InvestmentsTaxResponse(BaseModel):
    """Investments tax center: realized gains, escrow and wash locks."""

    as_of: str
    tax_rate: Decimal
    realized_pnl_total: Decimal
    dividend_total: Decimal
    net_taxable_total: Decimal
    estimated_tax_total: Decimal
    escrow_accrued: Decimal
    escrow_swept: Decimal
    escrow_unswept: Decimal
    years: List[TaxYearSummary]
    quarters: List[TaxQuarterSummary]
    wash_locks: List[TaxWashLockView]


# ---------------------------------------------------------------------------
# §11.6 tax hub upgrades (safe harbor, wash-sale calendar, tax package)
# ---------------------------------------------------------------------------


class TaxSafeHarborResponse(BaseModel):
    """
    §11.6a: the current tax year's safe-harbor tracker. ``paid_to_date``
    counts withholding (box 2 of the year's tax documents) plus the
    estimated tax of every quarter whose due date has passed; the target is
    90% of the year's estimated investment tax (the 90%-of-current-year
    proxy — prior-year comparison is skipped because nothing stores it).
    """

    year: int
    estimated_tax_total: Decimal
    withheld_total: Decimal
    paid_to_date: Decimal
    safe_harbor_target: Decimal
    status: Literal["on_track", "short"]
    #: ``target − paid_to_date`` floored at zero.
    shortfall: Decimal


class TaxWashLockCalendarEntry(BaseModel):
    """One wash-sale lock inside a calendar week."""

    ticker: str
    unlock_date: str
    days_remaining: int
    active: bool


class TaxWashCalendarWeek(BaseModel):
    """A Monday-anchored week holding the locks that unlock within it."""

    week_start: str
    locks: List[TaxWashLockCalendarEntry]


class TaxWashCalendarResponse(BaseModel):
    """§11.6b: wash-sale locks grouped by unlock week, ascending."""

    as_of: str
    total_locks: int
    weeks: List[TaxWashCalendarWeek]
    next_unlock: Optional[TaxWashLockCalendarEntry] = None


class CategoryBaselineResponse(BaseModel):
    """Rolling per-category monthly baselines that seed the lever sliders."""

    categories: Dict[str, Decimal]
    baseline_months: int
    method: Literal["mean", "median"] = "mean"
    exclude_outliers: bool = False


class ProvenanceResponse(BaseModel):
    """One-line assumption provenance stamp for a forecast export."""

    provenance: str


class OverallScenarioRequest(BaseModel):
    """What-if levers for the combined Overall playground."""

    model_config = ConfigDict(extra="forbid")

    months: Optional[int] = Field(default=None, ge=1, le=120)
    income_amounts: Optional[Dict[str, Decimal]] = None
    payment_amounts: Optional[Dict[str, Decimal]] = None

    @field_validator("income_amounts", "payment_amounts", mode="before")
    @classmethod
    def _validate_amounts(cls, value: object) -> Optional[Dict[str, Decimal]]:
        if value is None:
            return None
        if not isinstance(value, dict):
            raise ValueError("Category amounts must be an object")
        cleaned: Dict[str, Decimal] = {}
        for key, raw in value.items():
            parsed = _strict_decimal(raw, str(key))
            if parsed < Decimal("0.00"):
                raise ValueError(f"{key} must be non-negative")
            cleaned[str(key)] = parsed
        return cleaned

    @field_validator("income_amounts", "payment_amounts")
    @classmethod
    def _validate_amount_count(cls, value: Optional[Dict[str, Decimal]]) -> Optional[Dict[str, Decimal]]:
        if value is not None and len(value) > 50:
            raise ValueError("At most 50 category levers")
        return value


class OverallScenarioResponse(BaseModel):
    assumptions: OverallSettings
    starting_investment_value: Decimal
    starting_net_worth: Decimal
    starting_cash: Decimal
    horizon_months: int
    scenarios: List[ForecastScenarioSeries]


class SensitivityRequest(BaseModel):
    """
    One-lever-at-a-time sensitivity query for the combined playground.

    Each entry nudges exactly one saved assumption by the given delta
    (percentage points for rates, dollars for amounts) and measures the
    change in net worth at the horizon versus the saved plan.
    """

    model_config = ConfigDict(extra="forbid")

    months: Optional[int] = Field(default=None, ge=1, le=120)
    return_delta_percent: Optional[Decimal] = None
    deposit_delta: Optional[Decimal] = None
    growth_delta_percent: Optional[Decimal] = None
    inflation_delta_percent: Optional[Decimal] = None
    payments_delta: Optional[Decimal] = None

    @field_validator(
        "return_delta_percent", "deposit_delta", "growth_delta_percent",
        "inflation_delta_percent", "payments_delta", mode="before"
    )
    @classmethod
    def _validate_deltas(cls, value: object) -> Optional[Decimal]:
        if value is None:
            return None
        return _strict_decimal(value, "delta")


class SensitivityEntry(BaseModel):
    """One ranked lever and its net-worth impact at the horizon."""

    lever: str
    label: str
    delta: Decimal
    baseline_net_worth: Decimal
    nudged_net_worth: Decimal
    net_worth_delta: Decimal


class SensitivityResponse(BaseModel):
    assumptions: OverallSettings
    horizon_months: int
    baseline_net_worth: Decimal
    entries: List[SensitivityEntry]


class ConfidenceBandsRequest(BaseModel):
    """Deterministic low/base/high envelope for the combined forecast."""

    model_config = ConfigDict(extra="forbid")

    months: Optional[int] = Field(default=None, ge=1, le=120)
    # Percentage-point shifts applied to the three rate assumptions.
    return_delta_percent: Decimal = Field(default=Decimal("2.00"))
    growth_delta_percent: Decimal = Field(default=Decimal("1.00"))
    inflation_delta_percent: Decimal = Field(default=Decimal("1.00"))

    @field_validator(
        "return_delta_percent", "growth_delta_percent",
        "inflation_delta_percent", mode="before",
    )
    @classmethod
    def _validate_deltas(cls, value: object) -> Decimal:
        return _strict_decimal(value, "delta")


class ConfidenceBandsResponse(BaseModel):
    assumptions: OverallSettings
    horizon_months: int
    # Per-month envelopes: low = pessimistic, base = saved plan, high =
    # optimistic. All three share the same month labels.
    months: List[str]
    low: List[Decimal]
    base: List[Decimal]
    high: List[Decimal]
    # The spread actually applied, so the UI can explain the envelope.
    return_delta_percent: Decimal
    growth_delta_percent: Decimal
    inflation_delta_percent: Decimal


class DeflateRequest(BaseModel):
    """Deflate a money curve to today's purchasing power."""

    model_config = ConfigDict(extra="forbid")

    values: List[Decimal]
    # Monthly deflation rate in percent (e.g. "2.00" for 2%/month).
    monthly_rate_percent: Decimal

    @field_validator("values", mode="before")
    @classmethod
    def _validate_values(cls, value: object) -> List[Decimal]:
        if not isinstance(value, list):
            raise ValueError("Values must be a list of decimal strings")
        return [_strict_decimal(item, "value") for item in value]

    @field_validator("monthly_rate_percent", mode="before")
    @classmethod
    def _validate_rate(cls, value: object) -> Decimal:
        return _strict_decimal(value, "monthly_rate_percent")


class DeflateResponse(BaseModel):
    values: List[Decimal]


def deflate_values(payload: DeflateRequest) -> List[Decimal]:
    """
    Deflate a money curve to today's purchasing power.

    Value i (0-based) is divided by ``(1 + rate)^i`` where
    ``rate = monthly_rate_percent / 100``; the first value is always
    undiscounted. The division uses Decimal arithmetic with cents
    precision (ROUND_HALF_UP), so the result is a money string the UI can
    format directly.
    """
    rate = payload.monthly_rate_percent / Decimal("100")
    factor = Decimal("1") + rate
    if factor <= Decimal("0"):
        raise ValueError("Deflation rate must be greater than -100%")
    out: List[Decimal] = []
    for index, value in enumerate(payload.values):
        if index == 0:
            out.append(value)
            continue
        divisor = factor ** Decimal(index)
        if divisor == Decimal("0"):
            out.append(Decimal("0.00"))
            continue
        out.append((value / divisor).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        ))
    return out


# ---------------------------------------------------------------------------
# Incomes section
# ---------------------------------------------------------------------------


class IncomeMonthPoint(BaseModel):
    month: str
    income: Decimal


#: §12.7zl: the per-source monthly income series (the "did a payment stop
#: or dip" graph's data). One row per source (or "Unassigned") with its
#: per-month amount.
class SourceMonthPoint(BaseModel):
    month: str
    amount: Decimal


class SourceMonthlyRow(BaseModel):
    """One income source's monthly series over the window."""

    #: The source's name, or "Unassigned" for the rows with no bound source.
    source: str
    months: List[SourceMonthPoint]
    #: The source's total over the window (the sum of ``months``).
    total: Decimal


class SourceMonthlyResponse(BaseModel):
    """The per-source monthly income series (§12.7zl).

    Every month in the window appears on every row (zeros included) so the
    chart's x-axis is shared and a stopped payment reads as a drop to zero.
    """

    period_start: datetime
    period_end: datetime
    months: List[str]
    sources: List[SourceMonthlyRow]


class IncomeReportResponse(BaseModel):
    period_start: datetime
    period_end: datetime
    total_income: Decimal
    income_by_category: Dict[str, Decimal]
    income_percentages: Dict[str, Decimal]
    monthly: List[IncomeMonthPoint]
    transactions: List[TransactionResponse]
    #: S4 (§5.1/R1): the persisted gross-to-net allocation slices per
    #: transaction id (only income transactions carry any).
    allocations_by_transaction: Dict[int, List[IncomeAllocationResponse]]
    #: §12.7zh: income with no bound source — the amount and row count the
    #: waterfall files under "Unassigned", surfaced so the user knows a
    #: source still needs binding.
    unassigned_income: Decimal = Decimal("0.00")
    unassigned_count: int = 0
    #: Distinct sources the window's income rows actually bind to.
    bound_source_count: int = 0


class IncomeForecastPoint(BaseModel):
    month: str
    projected_income: Decimal
    cumulative_income: Decimal


class IncomeForecastResponse(BaseModel):
    assumptions: IncomesSettings
    history_monthly_average: Decimal
    recurring_schedule_count: int = 0
    baseline_method: Literal["mean", "median"] = "mean"
    baseline_exclude_outliers: bool = False
    points: List[IncomeForecastPoint]


# ---------------------------------------------------------------------------
# Payments section
# ---------------------------------------------------------------------------


class PaymentMonthPoint(BaseModel):
    month: str
    payments: Decimal


class PaymentReportResponse(BaseModel):
    period_start: datetime
    period_end: datetime
    total_payments: Decimal
    payments_by_category: Dict[str, Decimal]
    payment_percentages: Dict[str, Decimal]
    child_support_paid: Decimal
    mortgage_paid: Decimal
    monthly: List[PaymentMonthPoint]
    transactions: List[TransactionResponse]
    #: §12.7zh: rows in a catchall category (Uncategorized / Other Expenses)
    #: — the rule set's health, so mis-filed imports are visible.
    uncategorized_count: int = 0
    uncategorized_amount: Decimal = Decimal("0.00")


class PaymentForecastPoint(BaseModel):
    month: str
    projected_payments: Decimal
    cumulative_payments: Decimal


class CategoryMonthPoint(BaseModel):
    """One category's spend in one month (§12.7zl — the stacked chart).

    The category lives on the enclosing row, so a point carries only the
    month + amount — the service emits exactly this shape.
    """

    month: str
    amount: Decimal


class CategoryMonthlyRow(BaseModel):
    """One category's monthly spend series over the window."""

    category: str
    months: List[CategoryMonthPoint]
    total: Decimal


class CategoryMonthlyResponse(BaseModel):
    """The per-category monthly spend series (§12.7zl).

    The top ``top`` categories by window total (the rest collapse into the
    "Other" row), every month present on every row (zeros included) so the
    stacked chart's x-axis is shared.
    """

    period_start: datetime
    period_end: datetime
    months: List[str]
    categories: List[CategoryMonthlyRow]


class PaymentForecastResponse(BaseModel):
    assumptions: PaymentsSettings
    history_monthly_average: Decimal
    recurring_schedule_count: int = 0
    baseline_method: Literal["mean", "median"] = "mean"
    baseline_exclude_outliers: bool = False
    points: List[PaymentForecastPoint]


class BudgetStatusRow(BaseModel):
    """§11.8: one category's budget target vs. trailing-month actual spend."""

    category: str
    target: Decimal
    #: Mean monthly spend over the window (window total ÷ months; inactive
    #: months count as zero — the same convention as the mean baselines).
    actual: Decimal
    #: ``actual − target`` (positive = over budget).
    delta: Decimal
    over: bool


class BudgetStatusResponse(BaseModel):
    #: Trailing calendar months the actuals cover (this month included).
    months: int
    rows: List[BudgetStatusRow]
    total_target: Decimal
    total_actual: Decimal


# ---------------------------------------------------------------------------
# Calibration (forecast-vs-actual)
# ---------------------------------------------------------------------------


CALIBRATION_SECTIONS = ("incomes", "payments", "overall")
CALIBRATION_METRICS = ("income", "payments", "net_worth")


class CalibrationSnapshotResponse(BaseModel):
    """One saved projection captured for a calendar month."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    section: str
    month: str
    projected_value: Decimal
    provenance: str
    updated_at: datetime


class CalibrationEntry(BaseModel):
    """Projected-vs-realized comparison for one snapshot month."""

    month: str
    projected: Decimal
    actual: Optional[Decimal] = None
    #: ``actual − projected``; null until the month has realized data.
    delta: Optional[Decimal] = None
    #: ``(actual − projected) / |projected| × 100``; null when the
    #: projection is zero or the month has not realized yet.
    error_percent: Optional[Decimal] = None


class CalibrationSummary(BaseModel):
    """Aggregate error across the realized snapshot months."""

    section: str
    metric: str
    months_compared: int
    #: Mean signed error percent (positive = the forecast ran high).
    mean_error_percent: Decimal
    #: Mean absolute error percent.
    mean_abs_error_percent: Decimal
    #: One-line verdict, e.g. "6-month income forecast averaged 8% high".
    verdict: str


class CalibrationResponse(BaseModel):
    section: str
    metric: str
    entries: List[CalibrationEntry]
    summary: Optional[CalibrationSummary] = None


# ---------------------------------------------------------------------------
# §11.7 alerts (web-only feed)
# ---------------------------------------------------------------------------


AlertSeverity = Literal["info", "warning", "critical"]


class AlertItem(BaseModel):
    """One computed alert; ``key`` is stable for client-side dedupe/order."""

    key: str
    severity: AlertSeverity
    message: str
    #: ISO date when the alert is due (bills/dips), else null.
    due_date: Optional[str] = None


class AlertsResponse(BaseModel):
    #: The date the feed was computed (ISO).
    as_of: str
    #: Sorted by severity (critical first), then key.
    alerts: List[AlertItem]


class AlertAckRequest(BaseModel):
    """§12.7zc: acknowledge (clear) one or more alerts by key."""

    model_config = ConfigDict(extra="forbid")

    #: The alert keys to acknowledge; the feed stores each key together
    #: with its current due-date, so the alert re-fires on its next
    #: occurrence.
    keys: List[str] = Field(min_length=1, max_length=200)

    @field_validator("keys")
    @classmethod
    def _strip_keys(cls, value: List[str]) -> List[str]:
        cleaned = [item.strip() for item in value if str(item).strip()]
        if not cleaned:
            raise ValueError("At least one alert key is required")
        return cleaned


class AlertAckResponse(BaseModel):
    """The result of one acknowledge call."""

    model_config = ConfigDict(extra="forbid")

    #: How many keys the acknowledge actually recorded (idempotent: keys
    #: already acknowledged with the same due-date are not re-counted).
    acknowledged: int


class CaptureSnapshotsResponse(BaseModel):
    """Result of a snapshot capture (settings save or daily runner)."""

    captured: List[str]
    sections: List[str]
    skipped_sections: List[str]


# ---------------------------------------------------------------------------
# Named scenarios
# ---------------------------------------------------------------------------

SCENARIO_SECTIONS = ("investments", "incomes", "payments", "overall")
SCENARIO_NAME_MAX_LENGTH = 80
SCENARIO_PAYLOAD_MAX_BYTES = 8192


def _reject_json_floats(value: Any, path: str = "payload") -> None:
    """Money and assumptions travel as strings; never store JSON floats."""
    if isinstance(value, float):
        raise ValueError(
            f"{path} must not contain JSON numbers with decimals; send strings"
        )
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValueError(f"{path} keys must be strings")
            _reject_json_floats(item, f"{path}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _reject_json_floats(item, f"{path}[{index}]")


def _validate_scenario_name(value: str) -> str:
    stripped = value.strip()
    if not stripped:
        raise ValueError("Scenario name cannot be blank")
    if len(stripped) > SCENARIO_NAME_MAX_LENGTH:
        raise ValueError(
            f"Scenario name must be at most {SCENARIO_NAME_MAX_LENGTH} characters"
        )
    return stripped


def _validate_scenario_payload(value: Dict[str, Any]) -> Dict[str, Any]:
    _reject_json_floats(value)
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"))
    if len(encoded.encode("utf-8")) > SCENARIO_PAYLOAD_MAX_BYTES:
        raise ValueError(
            f"Scenario payload must be at most {SCENARIO_PAYLOAD_MAX_BYTES} bytes"
        )
    return value


class NamedScenarioCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    section: Literal["investments", "incomes", "payments", "overall"]
    name: str
    payload: Dict[str, Any] = Field(default_factory=dict)

    @field_validator("name")
    @classmethod
    def _check_name(cls, value: str) -> str:
        return _validate_scenario_name(value)

    @field_validator("payload")
    @classmethod
    def _check_payload(cls, value: Dict[str, Any]) -> Dict[str, Any]:
        return _validate_scenario_payload(value)


class NamedScenarioUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Optional[str] = None
    payload: Optional[Dict[str, Any]] = None

    @field_validator("name")
    @classmethod
    def _check_name(cls, value: Optional[str]) -> Optional[str]:
        return None if value is None else _validate_scenario_name(value)

    @field_validator("payload")
    @classmethod
    def _check_payload(
        cls, value: Optional[Dict[str, Any]]
    ) -> Optional[Dict[str, Any]]:
        return None if value is None else _validate_scenario_payload(value)


class NamedScenarioResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    section: str
    name: str
    payload: Dict[str, Any]
    created_at: datetime
    updated_at: datetime

    @field_validator("payload", mode="before")
    @classmethod
    def _parse_payload(cls, value: Any) -> Dict[str, Any]:
        if isinstance(value, str):
            try:
                parsed = json.loads(value)
            except json.JSONDecodeError as exc:
                raise ValueError("Stored scenario payload is not valid JSON") from exc
            if not isinstance(parsed, dict):
                raise ValueError("Stored scenario payload must be a JSON object")
            return parsed
        if isinstance(value, dict):
            return value
        raise ValueError("Stored scenario payload must be a JSON object")


class ScenarioOverlayRequest(BaseModel):
    """Replay selected saved scenarios as chart overlay curves."""

    model_config = ConfigDict(extra="forbid")

    section: Literal["investments", "incomes", "payments", "overall"]
    # Scenario ids to replay; each must belong to the section.
    ids: List[int] = Field(min_length=1, max_length=10)
    months: Optional[int] = Field(default=None, ge=1, le=120)


class ScenarioOverlaySeries(BaseModel):
    """One replayed saved scenario curve with a delta-at-horizon readout."""

    id: int
    name: str
    key: str
    label: str
    points: List[ForecastScenarioPoint]
    baseline_value: Decimal
    scenario_value: Decimal
    delta_at_horizon: Decimal


class ScenarioOverlayResponse(BaseModel):
    section: str
    horizon_months: int
    baseline_value: Decimal
    overlays: List[ScenarioOverlaySeries]


# ---------------------------------------------------------------------------
# Document extraction (W-2 / mortgage / bank statement uploads)
# ---------------------------------------------------------------------------

#: Hard bound so a pasted/uploaded document cannot exhaust the request.
MAX_DOCUMENT_TEXT_CHARS = 400_000


class DocumentPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    filename: str = Field(min_length=1, max_length=200)
    content_type: str = Field(default="text/plain", max_length=80)
    # Document text (the browser reads it with file.text()); required unless
    # a PDF text layer is supplied via raw_base64. Kept in the request so
    # preview and commit are both pure-JSON like the CSV importer.
    text: Optional[str] = Field(default=None, max_length=MAX_DOCUMENT_TEXT_CHARS)
    kind: Optional[Literal["w2", "tax_1099", "mortgage", "bank_statement"]] = None
    # Optional raw PDF bytes as a base64 string (PDF uploads only), so the
    # whole pipeline stays pure-JSON (no python-multipart in this slice).
    raw_base64: Optional[str] = Field(default=None, max_length=14_000_000)

    @field_validator("filename")
    @classmethod
    def _strip_filename(cls, value: str) -> str:
        return value.strip()


class MatchLabelRequest(BaseModel):
    """§12.7zzz22 (slice 22): the label-edit re-resolution request.

    No-LLM: the review UI posts the EDITED account label here and receives
    the existing-account match the deterministic chain resolves, so a label
    edit never pays for a re-extraction.
    """

    model_config = ConfigDict(extra="forbid")

    label: str = Field(min_length=1, max_length=200)

    @field_validator("label")
    @classmethod
    def _strip_label(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("label must not be blank")
        return stripped


class MatchLabelResponse(BaseModel):
    """§12.7zzz22 (slice 22): the re-resolution answer — the matched
    existing account, or null when the (possibly edited) label matches
    nothing and the user must create/choose one."""

    model_config = ConfigDict(extra="forbid")

    account: Optional[AccountResponse] = None


class DocumentDuplicateInfo(BaseModel):
    """§12.7zxc: the duplicate check's answer, BEFORE the LLM extraction runs.

    ``POST /api/documents/duplicate-check`` computes the document's sha256
    fingerprint and matches it against the committed audit rows. When the
    document is a duplicate the UI asks "extract anyway?"; a "keep" answer
    re-runs the normal preview (extraction included). This endpoint keeps
    the expensive extraction off the table for a duplicate the user discards.
    """

    #: Sniffed or user-chosen kind ("" when the text carries no kind keyword
    #: and no explicit kind was sent — the UI then sends one to the check).
    kind: str = ""
    #: The sha256 fingerprint the check matched against ("" when the
    #: fingerprint could not be computed — e.g. an empty upload with no text).
    fingerprint: str = ""
    #: Page count of the prepared text (PDF pages or the pasted text).
    page_count: int = 0
    #: True when a committed audit row already carries this fingerprint.
    duplicate: bool
    #: The prior import's filename (null when not a duplicate).
    duplicate_of: Optional[str] = None


class DocumentPreview(BaseModel):
    kind: Literal["w2", "tax_1099", "mortgage", "bank_statement"]
    filename: str
    source: Literal["pdf-text-layer", "pdf-ocr", "pdf-no-text-layer", "upload-text"]
    page_count: int
    duplicate: bool
    duplicate_of: Optional[str] = None
    warnings: List[str]
    #: Validated per-kind extraction; money travels as decimal strings.
    fields: Dict[str, Any]
    #: Minimum per-page mean OCR confidence (0-100) across OCR'd pages;
    #: null when the document was not OCR'd or OCR returned no confidence
    #: (fail-safe — never blocks the preview).
    ocr_confidence: Optional[float] = None
    #: S1 binding (bank statements only): the effective account labels in
    #: first-appearance order (one per import group), so the review UI can
    #: offer an account per group before commit. Empty for other kinds.
    account_labels: List[str] = []
    #: For each account label, the existing accounts row matched by the
    #: deterministic label/number resolution (D11), or null when the label
    #: matches nothing and the user must create/choose one.
    account_matches: List[Optional[AccountResponse]] = []
    #: §12.7zzz22 (slice 22): the STRIPPED source lines the extraction
    #: actually saw (the boilerplate-stripper's output — one page per
    #: blank-line block). A page that strips to nothing keeps its original
    #: text (the fail-safe). Read-only echo under the review edit form so
    #: the user can verify the extracted values against what the model read.
    stripped_text: str = ""
    #: §12.7zf: for each account label, the SUGGESTED account kind when the
    #: statement's own text identifies one and the deterministic label
    #: parser did not (``suggested_kind[index]``), else null. The create
    #: form pre-fills its Type select from this; the suggestion is derived
    #: from the extracted ``account_type`` words (checking/savings/credit/
    #: investment …) and the BOA product names (``Adv Plus Banking`` →
    #: checking). Aligned 1:1 with ``account_labels``; empty for other kinds.
    suggested_kinds: List[Optional[str]] = []


class CommittedAccountLabel(BaseModel):
    """One account label the commit bound or auto-created (confirmation panel)."""

    #: The statement's effective account label, verbatim.
    label: str
    #: The accounts row the label's rows are now bound to.
    account: AccountResponse


class AccountSpec(BaseModel):
    """One statement label's parsed account identity (D11).

    The deterministic split the statement label parser produces — the
    institution words, the kind keyword's type, the digits-only account
    number — plus the optional user-chosen ``display_name``. Built by
    :func:`api.services.accounts.spec_from_label` and reused as the
    create-account payload on the commit path.
    """

    institution: str = Field(default="", max_length=120)
    kind: str = "other"
    #: Digits-only normalized number ("" when the label carries none).
    account_number: str = Field(default="", max_length=40)
    #: The label verbatim (capped at 120 chars) — the create form's
    #: pre-filled label.
    label: str = Field(default="", max_length=120)
    #: The user's chosen name ("" when unset — label/institution show).
    display_name: str = Field(default="", max_length=120)


class DocumentCommitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    filename: str = Field(min_length=1, max_length=200)
    content_type: str = Field(default="text/plain", max_length=80)
    text: Optional[str] = Field(default=None, max_length=MAX_DOCUMENT_TEXT_CHARS)
    raw_base64: Optional[str] = Field(default=None, max_length=14_000_000)
    kind: Literal["w2", "tax_1099", "mortgage", "bank_statement"]
    #: §11.5a: the full fields object from the preview, optionally edited by
    #: the user before commit. When provided, the LLM extraction is skipped
    #: and the values are validated against the kind's fields model (missing
    #: keys or bad values → 422). Null keeps the re-extract-from-bytes path.
    fields: Optional[Dict[str, Any]] = None
    #: S1 binding (bank statements only): one accounts row per effective
    #: account label, in first-appearance order of the statement's groups.
    #: The commit validates the list length against the account groups and
    #: binds each group's rows to its account; null leaves rows unbound.
    account_ids: Optional[List[int]] = None
    #: The statement preview's create-new flow: one spec per effective
    #: account label, aligned 1:1 with the groups (null = that label binds
    #: to its ``account_ids`` entry or auto-creates silently). The commit
    #: creates the spec'd account (reusing an existing one when the
    #: normalized institution+number already exists) and binds the label's
    #: rows to it — the user's name/number choice wins over the silent
    #: auto-create.
    account_specs: Optional[List[Optional[AccountSpec]]] = None
    #: §12.7zv: run the AI/regex enrichment half (the category-gate
    #: suggestions) alongside the plan for bank statements. The commit's
    #: own path never enriches — the dry run may call the gate so the
    #: review grid can show the proposed pairings before the user accepts
    #: them. Other kinds ignore this flag.
    enrich: bool = True

    @field_validator("filename")
    @classmethod
    def _strip_filename(cls, value: str) -> str:
        return value.strip()

    @field_validator("account_ids")
    @classmethod
    def _validate_account_ids(cls, value: Optional[List[int]]) -> Optional[List[int]]:
        if value is None:
            return value
        cleaned: List[int] = []
        for item in value:
            if not isinstance(item, int) or isinstance(item, bool) or item < 1:
                raise ValueError("account_ids entries must be positive integers")
            cleaned.append(item)
        return cleaned


class DocumentCommitResult(BaseModel):
    status: Literal["committed"]
    #: tax_documents / mortgage row id; null for bank-statement commits.
    document_id: Optional[int] = None
    #: §12.7zh: the document_imports audit row this commit created (all
    #: kinds) — the consolidated history tab's anchor id.
    audit_id: Optional[int] = None
    #: Bank rows committed through the imports path.
    imported: int = 0
    skipped_duplicates: int = 0
    #: Import batch grouping the bank rows (null for non-bank commits).
    #: A combined multi-account statement commits one batch per account —
    #: this is the first batch id, kept for backward compatibility.
    batch_id: Optional[int] = None
    #: Every import batch created by this commit (one per effective account
    #: label; empty for non-bank commits and for all-duplicate commits).
    batch_ids: List[int] = []
    #: Confirmation-panel rows (bank statements only): one per account label
    #: whose rows are bound — either to a user-selected/pre-matched account
    #: or to an account the commit auto-created. Empty when nothing bound.
    bound_accounts: List[CommittedAccountLabel] = []
    #: Mortgage commits only: the suggested recurring-schedule payload
    #: (identical shape to :class:`MortgageSuggestionResponse`) so the
    #: commit response can offer "seed the monthly schedule" in one step.
    #: Null when the statement cannot seed one (missing/non-positive
    #: ``total_payment``).
    schedule_suggestion: Optional[MortgageSuggestionResponse] = None
    warnings: List[str]


class TaxDocumentResponse(BaseModel):
    """Read-only W-2/1099 tax record; money travels as decimal strings."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    tax_year: int
    issuer: str
    ein: str
    state: str
    #: ``"W-2"``, ``"1099-INT"`` or ``"1099-DIV"``.
    form_type: str
    box1_wages: Optional[Decimal] = None
    box2_federal_withheld: Optional[Decimal] = None
    box3_ss_wages: Optional[Decimal] = None
    box4_ss_tax: Optional[Decimal] = None
    box5_medicare_wages: Optional[Decimal] = None
    box6_medicare_tax: Optional[Decimal] = None
    box16_state_wages: Optional[Decimal] = None
    box17_state_tax: Optional[Decimal] = None
    created_at: datetime


class MortgagePaymentResponse(BaseModel):
    """One past-payment row of a committed mortgage statement (§slice A).

    Mirrors ``PaymentHistoryRow`` (the extraction shape): the payment date
    plus the per-component money values. §12.7zvw: the two last-month legs
    ride their true names (``principal`` / ``interest`` — the old
    ``principal_and_interest``/``ytd_interest`` names held exactly these
    two figures) and the YTD column's interest figure has its own home
    (``ytd_interest``). Money is typed ``Decimal`` like every other
    response field here — the response JSON serializes to strings, matching
    ``MortgageStatementResponse``'s decimal-string money contract.
    """

    model_config = ConfigDict(from_attributes=True)

    payment_date: Optional[date] = None
    #: §12.7zvw: the last-month Principal leg (renamed from
    #: ``principal_and_interest``, which always held it).
    principal: Optional[Decimal] = None
    #: §12.7zvw: the last-month Interest leg (renamed from
    #: ``ytd_interest``, which the extraction always filled with it).
    interest: Optional[Decimal] = None
    escrow: Optional[Decimal] = None
    total: Optional[Decimal] = None
    #: §12.7zvw: the "Paid Year to Date" Interest figure (NEW — the YTD
    #: column's interest leg; the other three YTD figures ride
    #: ``ytd_principal``/``ytd_escrow``/``ytd_total``).
    ytd_interest: Optional[Decimal] = None
    #: §12.7zxn: the breakdown's "Paid Year to Date" column figures.
    ytd_principal: Optional[Decimal] = None
    ytd_escrow: Optional[Decimal] = None
    ytd_total: Optional[Decimal] = None


class MortgageActivityResponse(BaseModel):
    """One Transaction Activity line of a committed mortgage statement (§12.7zxn).

    Mirrors the extraction's ``ActivityRow`` (Date / Description / Charges /
    Payments). Money is typed ``Decimal`` like every other response field
    here — the response JSON serializes to strings, matching
    ``MortgageStatementResponse``'s decimal-string money contract.
    """

    model_config = ConfigDict(from_attributes=True)

    date: Optional[date] = None
    description: str = ""
    charges: Optional[Decimal] = None
    payments: Optional[Decimal] = None


class MortgageStatementResponse(BaseModel):
    """One committed mortgage statement; money travels as decimal strings."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    lender: str
    loan_number: str
    #: §12.7zpq (slice B): the loan family — mortgage/auto/student/card.
    #: Not-null with a "mortgage" default: the pre-slice rows read as
    #: mortgages until a re-commit records the extracted family.
    loan_type: str = "mortgage"
    statement_date: Optional[date] = None
    due_day: Optional[int] = None
    total_payment: Optional[Decimal] = None
    principal: Optional[Decimal] = None
    interest: Optional[Decimal] = None
    escrow: Optional[Decimal] = None
    remaining_balance: Optional[Decimal] = None
    interest_rate_percent: Optional[Decimal] = None
    #: §12.7zxn: the loan's maturity date (the Account Information
    #: section's Maturity Date line).
    maturity_date: Optional[date] = None
    #: Fingerprint of the source document bytes (matches the audit row).
    source_sha256: str
    created_at: datetime
    #: §slice A: the statement's past-payment history (the
    #: ``mortgage_statement_payments`` children, statement order). The
    #: relationship fills it; standalone validation (the planner's
    #: ``model_copy`` replay of the ORM row) falls back to empty.
    payments: List[MortgagePaymentResponse] = []
    #: §12.7zxn: the statement's Transaction Activity lines (the
    #: ``mortgage_statement_activities`` children). Same list-response
    #: fallback contract as ``payments``.
    activity: List[MortgageActivityResponse] = []


class MortgageSuggestionResponse(BaseModel):
    """Suggested recurring-schedule payload for one mortgage statement.

    The shape matches :class:`RecurringEntryCreate` exactly, so the frontend
    can POST it straight to ``POST /api/tracker/recurring``. Money travels
    as a decimal string; no new create endpoint is needed.
    """

    kind: Literal["payment"]
    description: str
    category: str
    amount: Decimal
    start_date: date
    duration_months: int
    cadence: str
    notes: str


# ---------------------------------------------------------------------------
# §11.9 mortgage payoff planner
# ---------------------------------------------------------------------------


class MortgagePlannerPoint(BaseModel):
    """One amortization month of the payoff plan."""

    #: ``YYYY-MM`` label (the statement's anchor month + the step index).
    month: str
    interest: Decimal
    principal: Decimal
    #: The extra-principal what-if applied this month.
    extra: Decimal
    #: Remaining balance after this month's payment (0.00 once paid off).
    balance: Decimal
    paid_off: bool


class MortgagePlannerResponse(BaseModel):
    """Deterministic month-by-month amortization of one statement."""

    statement: MortgageStatementResponse
    #: ``interest_rate_percent / 100 / 12`` (6 decimal places).
    monthly_rate_percent: Decimal
    scheduled_payment: Decimal
    extra_principal: Decimal
    #: The planning horizon used (1..600).
    months: int
    paid_off: bool
    #: ``YYYY-MM`` when ``paid_off`` is true, else null.
    payoff_month: Optional[str] = None
    total_interest: Decimal
    total_principal: Decimal
    points: List[MortgagePlannerPoint]
    #: e.g. "Payment does not cover interest — no principal is paid until
    #: the balance falls."
    warnings: List[str] = []


class DocumentImportResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    filename: str
    source_sha256: str
    kind: str
    status: str
    #: The stored newline-joined warnings text, split for the response.
    warnings: List[str]
    created_at: datetime

    @field_validator("warnings", mode="before")
    @classmethod
    def _split_warnings(cls, value: Any) -> List[str]:
        if isinstance(value, list):
            return value
        if isinstance(value, str):
            if not value:
                return []
            return value.split("\n")
        raise ValueError("Stored warnings text must be a string")


# ---------------------------------------------------------------------------
# S1 accounts backbone (architecturalnotes.md §5.1)
# ---------------------------------------------------------------------------

#: §12.7zvv: one financial-institution ENTITY — the tier the user thinks
#: of as "an account" (Capital One, Navy Federal Credit Union). The parent
#: of every account; a card lost and reissued is a NEW account under the
#: SAME institution.
class FinancialInstitutionResponse(BaseModel):
    """Read-only institution row (canonical name + its alias variants)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    #: The canonical institution name (e.g. "Capital One").
    canonical_name: str
    #: The alias variants folded onto this entity (e.g. "NFCU",
    #: "Navy Federal Credit Union").
    aliases: List[str] = []
    created_at: datetime


class FinancialInstitutionCreate(BaseModel):
    """Create one institution (+ optional alias variants)."""

    model_config = ConfigDict(extra="forbid")

    canonical_name: str = Field(min_length=1, max_length=120)
    #: Name variants that resolve to this entity ("" entries skipped).
    aliases: List[str] = Field(default_factory=list)

    @field_validator("canonical_name")
    @classmethod
    def _strip_name(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Canonical name must not be blank")
        return stripped

    @field_validator("aliases")
    @classmethod
    def _strip_aliases(cls, value: List[str]) -> List[str]:
        return [alias.strip() for alias in value if alias.strip()]


class FinancialInstitutionsResponse(BaseModel):
    """The institution list (Banking settings + the account forms)."""

    institutions: List[FinancialInstitutionResponse]


#: Allowed account kinds; ``other`` is the fail-safe default.
ACCOUNT_KINDS = (
    "checking",
    "savings",
    "credit_card",
    "mortgage",
    "investment",
    "employer",
    "other",
)


class AccountCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    institution: str = Field(min_length=1, max_length=120)
    #: §12.7zvv: the financial-institution ENTITY id when the caller
    #: resolved one (the import path); null → the service resolves the
    #: ``institution`` string to an entity (alias family or create).
    financial_institution_id: Optional[int] = None
    kind: Literal[
        "checking",
        "savings",
        "credit_card",
        "mortgage",
        "investment",
        "employer",
        "other",
    ] = "other"
    #: Account/card number as parsed from statements (D11); "" when the
    #: institution never shows one. Digits, spaces and dashes only.
    account_number: str = Field(default="", max_length=40)
    label: str = Field(min_length=1, max_length=120)
    #: Optional user-chosen name (e.g. "Capital One"); the top display
    #: precedence. "" falls back to the label, then institution + number.
    display_name: str = Field(default="", max_length=120)
    is_asset: bool = True
    interest_rate_percent: Optional[Decimal] = None
    lender: str = Field(default="", max_length=120)
    loan_number: str = Field(default="", max_length=60)
    notes: str = Field(default="", max_length=2000)

    @field_validator("interest_rate_percent", mode="before")
    @classmethod
    def _none_to_null(cls, value: object) -> object:
        """Accept a cleared optional rate field sent as JSON null."""
        return value

    @field_validator(
        "institution", "account_number", "label", "lender", "loan_number", "notes"
    )
    @classmethod
    def _strip_text(cls, value: str) -> str:
        return value.strip()


class AccountUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    institution: Optional[str] = Field(default=None, min_length=1, max_length=120)
    #: §12.7zvv: re-point the account at another institution entity
    #: (null = untouched).
    financial_institution_id: Optional[int] = None
    kind: Optional[
        Literal[
            "checking",
            "savings",
            "credit_card",
            "mortgage",
            "investment",
            "employer",
            "other",
        ]
    ] = None
    account_number: Optional[str] = Field(default=None, max_length=40)
    label: Optional[str] = Field(default=None, min_length=1, max_length=120)
    #: Optional user-chosen name; "" clears it (the label shows again).
    display_name: Optional[str] = Field(default=None, max_length=120)
    is_asset: Optional[bool] = None
    interest_rate_percent: Optional[Decimal] = None
    lender: Optional[str] = Field(default=None, max_length=120)
    loan_number: Optional[str] = Field(default=None, max_length=60)
    notes: Optional[str] = Field(default=None, max_length=2000)
    #: Slice A (§12.7l): manual balance entry. ``balance`` is the Decimal
    #: string; ``balance_as_of`` (ISO date) defaults to today when omitted
    #: with a balance. A null ``balance`` clears the stored balance.
    balance: Optional[Decimal] = None
    balance_as_of: Optional[date] = None

    @field_validator("balance", mode="before")
    @classmethod
    def _validate_balance(cls, value: object) -> Optional[Decimal]:
        if value is None:
            return None
        return _strict_decimal(value, "balance")

    @field_validator(
        "institution", "account_number", "label", "lender", "loan_number", "notes"
    )
    @classmethod
    def _strip_optional(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None


class AccountResponse(BaseModel):
    """Read-only account row; money travels as a decimal string."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    #: §12.7zvv: the financial-institution entity id (the tier above this
    #: account — Capital One, NFCU, BOA).
    financial_institution_id: int = 0
    #: The institution's canonical name (denormalized read cache).
    institution: str
    kind: str
    account_number: str
    label: str
    #: The user-chosen name ("" when unset — label/institution show instead).
    display_name: str = ""
    is_asset: bool
    interest_rate_percent: Optional[Decimal] = None
    lender: str
    loan_number: str
    notes: str
    #: Slice A (§12.7l): the account's latest known balance (Decimal TEXT),
    #: null until a statement import or a manual entry records one.
    balance: Optional[Decimal] = None
    #: The ``YYYY-MM-DD`` date the stored balance belongs to.
    balance_as_of: Optional[date] = None
    #: Transactions bound to this account (attached by the router).
    transaction_count: int = 0
    created_at: datetime
    updated_at: datetime


class AccountsResponse(BaseModel):
    accounts: List[AccountResponse]


class CashPositionRow(BaseModel):
    """One asset account's stored balance in the cash-position summary."""

    account_id: int
    label: str
    #: The user-chosen name ("" when unset — label/institution show instead).
    display_name: str = ""
    institution: str
    kind: str
    #: The stored balance (null when no statement or manual entry exists).
    balance: Optional[Decimal] = None
    #: The ``YYYY-MM-DD`` date the balance belongs to (null with it).
    balance_as_of: Optional[date] = None


class CashPositionResponse(BaseModel):
    """Slice A (§12.7l): the true cash view — what's actually in the bank.

    ``rows`` lists every asset account (balance null until recorded);
    ``total`` sums the recorded balances only. ``suggested_starting_cash``
    is the total the Overall settings can adopt so the cash-flow calendar
    and the dip alerts start from real money.
    """

    rows: List[CashPositionRow]
    total: Decimal
    suggested_starting_cash: Decimal


class AccountMatch(BaseModel):
    """One import-path account resolution result (D11 binding)."""

    #: The normalized account number the importer parsed ("" when none).
    account_number: str
    #: Existing account matched by normalized ``(institution, number)``,
    #: or null when the importer must propose a new account.
    account: Optional[AccountResponse] = None
    #: Suggested label when no account matched (statement account line or
    #: filename stem), truncated to 120 chars.
    suggested_label: str = ""


class AccountBindRequest(BaseModel):
    """Bind transactions (and optionally a batch) to one account."""

    account_id: int
    #: Restrict the binding to one import batch; null binds every row
    #: currently unbound.
    import_batch_id: Optional[int] = None


class AccountBindResult(BaseModel):
    bound: int
    account_id: int


class TransactionDestinationRequest(BaseModel):
    """Set an unpaired transfer row's destination (the grid's per-row
    "set where it goes" control — the 2026-12-30 transfer-destination
    model).

    ``to_account_id`` is the account the transfer goes to ON RECORD: the
    endpoint forms a one-leg Transfer (the row's account → the selected
    one), stamps the row's pair link + ``outflow`` direction, and the
    row's Bound / "Goes to" columns then read the selected account (the
    counterpart side). ``None`` unbinds: the pair link clears and the
    transfer row dies when no other leg references it.
    """

    model_config = ConfigDict(extra="forbid")

    #: The destination account on record; null unbinds the row.
    to_account_id: Optional[int] = None


class TransactionDestinationResult(BaseModel):
    """The bound row after a destination change (the grid refreshes on it)."""

    transaction: TransactionResponse
    #: The Transfer row the row now belongs to (null when unbound).
    transfer_id: Optional[int] = None


class TransferUpdate(BaseModel):
    """Partial edit of one transfer row (the Banking-settings surface).

    Every field is optional — the keys present are the fields updated.
    ``outflow_leg_id``/``inflow_leg_id`` re-link the pair's legs: the
    outflow leg is the money-LEAVING side (its account becomes
    ``from_account_id`` unless ``from_account_id`` is given), the
    inflow leg the money-ARRIVING side. When both legs are provided the
    transfer amount is re-derived from the outflow leg's magnitude; a
    given ``amount`` must then match. ``None`` on a leg id unlinks that
    leg (keeping the other side's stamp).
    """

    model_config = ConfigDict(extra="forbid")

    transfer_date: Optional[datetime] = None
    amount: Optional[Decimal] = None
    #: Account the money leaves (null unbinds the side).
    from_account_id: Optional[int] = None
    #: Account the money enters (null unbinds the side).
    to_account_id: Optional[int] = None
    note: Optional[str] = Field(default=None, max_length=300)
    #: The money-leaving leg transaction to re-link to this transfer.
    outflow_leg_id: Optional[int] = None
    #: The money-arriving leg transaction to re-link to this transfer.
    inflow_leg_id: Optional[int] = None

    @field_validator("amount", mode="before")
    @classmethod
    def _validate_amount(cls, value: object) -> Optional[Decimal]:
        if value is None:
            return None
        parsed = _strict_decimal(value, "amount")
        if parsed <= Decimal("0.00"):
            raise ValueError("Transfer amount must be positive")
        return parsed

    @field_validator("note")
    @classmethod
    def _strip_note(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        stripped = value.strip()
        return stripped if stripped else ""


class AccountActivityPoint(BaseModel):
    """One calendar month of one account's flows (Banking report)."""

    #: ``YYYY-MM`` calendar month.
    month: str
    inflow: Decimal
    outflow: Decimal
    net: Decimal
    transaction_count: int


class AccountActivityResponse(BaseModel):
    """Per-account monthly in/out series plus totals (Banking report tab)."""

    account: AccountResponse
    months: List[AccountActivityPoint]
    total_inflow: Decimal
    total_outflow: Decimal
    total_net: Decimal
    #: Transactions still unbound to any account (backfill surface).
    unbound_transaction_count: int = 0
    unbound_inflow: Decimal = Decimal("0.00")
    unbound_outflow: Decimal = Decimal("0.00")


class AccountKindGroup(BaseModel):
    """Accounts grouped by kind for the Banking report overview."""

    kind: str
    accounts: List[AccountResponse]


class TransferRow(BaseModel):
    """One inter-account money movement (S2 / §5.1 / D2+D10)."""

    id: int
    transfer_date: datetime
    amount: Decimal
    #: Account the money leaves (null while the leg is unbound).
    from_account_id: Optional[int] = None
    #: Account the money enters (null while the leg is unbound).
    to_account_id: Optional[int] = None
    #: Display label for the from side ("" when the account is missing).
    from_label: str = ""
    #: Display label for the to side ("" when the account is missing).
    to_label: str = ""
    #: Human note for the movement (leg description when auto-paired).
    note: str = ""
    #: True when one or both legs are still unbound to an account.
    partially_bound: bool = False


class TransfersResponse(BaseModel):
    """The transfer ledger for the Banking report tab."""

    transfers: List[TransferRow]
    total_transfers: Decimal
    #: Number of transfer rows (one per pair, counted once — D2).
    transfer_count: int


class TransferMonthPoint(BaseModel):
    """One month's internal transfer total (§12.7zl)."""

    month: str
    amount: Decimal


class TransfersMonthlyResponse(BaseModel):
    """The monthly transfer totals (§12.7zl — the internal-flow chart).

    Every month from the first to the last transfer appears (zeros
    included) so the chart's x-axis is continuous.
    """

    months: List[TransferMonthPoint]
    total_transfers: Decimal


# ---------------------------------------------------------------------------
# S3 reconciliation (§5.4/R4) — deterministic, no LLM
# ---------------------------------------------------------------------------


class DepositReconciliationRow(BaseModel):
    """One calendar month of expected-vs-actual deposited income (§5.4).

    ``expected`` sums the account-bound recurring INCOME schedules that have
    an occurrence in the month (cadence-aware, duration-bounded);
    ``actual`` sums the positive transactions bound to the account. The
    variance is the gap the user investigates (D5: W-2 gross − allocations
    ≈ net deposited once the W-2 baseline exists).
    """

    #: ``YYYY-MM`` calendar month.
    month: str
    account_id: Optional[int] = None
    #: Display label of the reconciled account ("" when unbound).
    account_label: str = ""
    expected: Decimal
    actual: Decimal
    variance: Decimal


class TransferReconciliationRow(BaseModel):
    """One transfer's leg-accounting status (§5.4 transfer reconciliation).

    ``paired`` is true when both legs of the pair are linked
    (``transfer_pair_id`` + direction) and both sides are bound to
    accounts; ``flagged`` marks a transfer missing either — a surplus
    single leg or an unbound side awaiting the Banking-settings backfill.
    """

    transfer: TransferRow
    #: Both legs linked AND both account sides bound.
    paired: bool
    #: Human-readable reason the row is flagged ("" when paired).
    flag: str = ""


class LoanReconciliationRow(BaseModel):
    """One payment schedule vs the account's bound outflows (§5.4).

    ``matched`` counts the schedule's months with at least one bound
    outflow transaction in the month; ``mismatched`` counts months whose
    bound outflow total differs from the schedule's expected amount;
    ``unscheduled`` counts bound outflow months with no schedule behind
    them. Money travels as decimal strings.
    """

    #: Display label of the payment schedule (description).
    description: str
    category: str
    #: The account the schedule is bound to ("" when unbound).
    account_label: str = ""
    account_id: Optional[int] = None
    expected_monthly: Decimal
    matched: int
    mismatched: int
    #: Months with bound outflows but no matching schedule occurrence.
    unscheduled: int
    #: ``ok`` when every scheduled month matched, ``review`` otherwise.
    status: Literal["ok", "review"]


class ReconciliationResponse(BaseModel):
    """The Banking report's reconciliation summary (§5.4/R4)."""

    deposits: List[DepositReconciliationRow]
    #: Account-bound income schedules whose expected month realized NO
    #: deposit at all (the most recent 3 trailing months; a partial
    #: deposit is a variance, not a miss). Feeds the alerts feed's
    #: ``deposit:{schedule_id}:{month}`` warnings.
    missing_deposit_count: int = 0
    transfers: List[TransferReconciliationRow]
    loans: List[LoanReconciliationRow]
    #: Number of transfers missing a leg or an account side.
    flagged_transfer_count: int
    #: ``ok`` when no transfer is flagged and no loan is in review.
    status: Literal["ok", "review"]


# ---------------------------------------------------------------------------
# S4 — Incomes rehaul: sources, allocation vocabulary, waterfall (§5.1/D4/D12)
# ---------------------------------------------------------------------------

#: Income source kinds (§5.1), mapped to the IRS income categories:
#: wages (``w2_employer`` — the D5 gross-baseline carriers), business/
#: freelance (``self_employed``), side gigs (``gig``), dividends/interest/
#: capital gains (``investments``), pensions/Social Security/IRA
#: (``retirement``), rents/royalties (``rental``), government assistance
#: (``benefits``), personal deposits (``personal``), misc income streams
#: (``other_income``) and the catch-all (``other``).
#: §12.7zt: the deposit-bucket income kinds come FIRST — a source is a
#: SOURCE OF INCOME, so the vocabulary leads with the streams the user
#: actually names (salary, rent, dividends, gifts, rewards, refund) and
#: keeps the legacy taxonomy after them.
IncomeSourceKind = Literal[
    "salary",
    "rent",
    "dividends",
    "gifts",
    "rewards",
    "refund",
    "w2_employer",
    "self_employed",
    "gig",
    "investments",
    "retirement",
    "rental",
    "benefits",
    "personal",
    "other_income",
    "other",
]

INCOME_SOURCE_KINDS: Tuple[IncomeSourceKind, ...] = (
    "salary",
    "rent",
    "dividends",
    "gifts",
    "rewards",
    "refund",
    "w2_employer",
    "self_employed",
    "gig",
    "investments",
    "retirement",
    "rental",
    "benefits",
    "personal",
    "other_income",
    "other",
)


class IncomeSourceCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    kind: IncomeSourceKind = "other"
    notes: str = Field(default="", max_length=2000)

    @field_validator("name", "notes")
    @classmethod
    def _strip_text(cls, value: str) -> str:
        return value.strip()


class IncomeSourceUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    kind: IncomeSourceKind
    notes: str = Field(default="", max_length=2000)

    @field_validator("name", "notes")
    @classmethod
    def _strip_text(cls, value: str) -> str:
        return value.strip()


class IncomeSourceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    kind: str
    notes: str
    created_at: datetime
    updated_at: datetime


class IncomeSourcesResponse(BaseModel):
    sources: List[IncomeSourceResponse]


class IncomeSourceBindRequest(BaseModel):
    """Bind unbound income transactions to one source."""

    model_config = ConfigDict(extra="forbid")

    #: Optional case-insensitive description substring narrowing the bind
    #: (None/blank binds every unbound income row).
    description_contains: Optional[str] = Field(default=None, max_length=120)


class IncomeSourceSuggestion(BaseModel):
    """One proposed (family → source) pairing (§12.7zk).

    The deterministic grouping of the unassigned positive non-transfer
    income rows into families, with the family's suggested source name,
    kind and the exact description substrings a ``PUT
    /sources/{id}/bind`` call should use. ``existing_source_id`` is set
    when a source with the same name already exists (the UI can offer a
    plain bind instead of a create).
    """

    model_config = ConfigDict(extra="forbid")

    #: Suggested source name (title-case of the family label).
    name: str
    #: The proposed kind for the family (§12.7zt: payroll → salary,
    #: a rent family → rent, a dividend family → dividends, a gift
    #: family → gifts, a refund family → refund, a rewards family →
    #: rewards; the rest → other_income). The UI shows the kind next
    #: to the name and the user can change it before accepting — the
    #: proposal is a starting point, not a verdict.
    kind: IncomeSourceKind
    #: Unassigned rows this family claims.
    row_count: int
    #: Total amount of the family's rows (decimal string, cents).
    amount: str
    #: Example descriptions (up to 5, the UI shows these as context).
    examples: List[str]
    #: Description substrings a bind call uses to match this family's
    #: rows (the normalized family label — case-insensitive).
    bind_needles: List[str]
    #: The existing source id when a same-named source already exists.
    existing_source_id: Optional[int] = None


class IncomeSourceSuggestionsResponse(BaseModel):
    """The unassigned-income source proposals, largest family first."""

    model_config = ConfigDict(extra="forbid")

    suggestions: List[IncomeSourceSuggestion]


class AllocationVocabularyResponse(BaseModel):
    """The editable allocation vocabulary (KVState-backed, D12)."""

    allocations: List[str]


class AllocationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    allocation: str = Field(min_length=1, max_length=80)

    @field_validator("allocation")
    @classmethod
    def _strip_allocation(cls, value: str) -> str:
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("Allocation name must not be empty")
        return trimmed


class WaterfallSourceRow(BaseModel):
    """One income source's aggregated deposits in the waterfall window."""

    source: str
    amount: Decimal


class WaterfallAllocationRow(BaseModel):
    """One allocation's aggregated slice in the waterfall window."""

    allocation: str
    amount: Decimal


class IncomeWaterfallResponse(BaseModel):
    """The gross-to-net waterfall report (§5.6 Incomes row).

    ``net_deposits`` is the sum of positive non-transfer income
    transactions in the window; ``allocated`` the sum of bound
    allocation slices; ``unallocated`` the remainder (the net deposited
    part of gross). ``by_source``/``by_allocation`` are the two
    breakdowns. ``w2_baseline`` is the latest W-2 box-1 gross with
    ``deposits_vs_gross`` — zero/absent until the W-2 exists (D5/D12).
    """

    period_start: datetime
    period_end: datetime
    net_deposits: Decimal
    allocated: Decimal
    unallocated: Decimal
    by_source: List[WaterfallSourceRow]
    by_allocation: List[WaterfallAllocationRow]
    #: Latest W-2 box-1 gross (null until a W-2 document exists).
    w2_baseline: Optional[Decimal] = None
    #: The W-2 issuer ("" when no W-2 exists).
    w2_issuer: str = ""
    #: The W-2 tax year (null when no W-2 exists).
    w2_year: Optional[int] = None
    #: Deposits minus the W-2 gross baseline (null without a W-2).
    deposits_vs_gross: Optional[Decimal] = None


# ---------------------------------------------------------------------------
# S5 — Banking forecast wiring (§5.5/R6, D6/D13)
# ---------------------------------------------------------------------------


class BankingForecastPoint(BaseModel):
    """One month of a per-account balance curve (decimal string)."""

    month: str
    balance: Decimal


class BankingForecastCurve(BaseModel):
    """One account's historical balance curve + its projection.

    ``history`` covers the trailing window (cumulative net of the bound
    transactions); ``projection`` extends the trailing-average monthly net
    forward. Accounts with no bound transactions are omitted.
    """

    account: AccountResponse
    history: List[BankingForecastPoint]
    projection: List[BankingForecastPoint]
    #: The trailing-average monthly net feeding the projection.
    average_monthly_net: Decimal
    #: The final historical balance (the projection's starting point).
    latest_balance: Decimal


class BankingForecastResponse(BaseModel):
    """The Banking forecast tab's per-account balance curves (§5.5)."""

    months: int
    projection_months: int
    curves: List[BankingForecastCurve]


class DebtLoanRow(BaseModel):
    """One loan's latest committed statement + its money rows (D13)."""

    statement: MortgageStatementResponse
    #: §12.7zxl: the statement's past-payment children (statement order) —
    #: the debt summary rides them so the DebtSummaryCard can render the
    #: shared history table (the statement ORM row alone ships ``[]``).
    payments: List[MortgagePaymentResponse] = []
    #: §12.7zxn/zxo: the statement's Transaction Activity lines (date
    #: order) — the DebtSummaryCard's expanded detail renders them.
    activity: List[MortgageActivityResponse] = []
    #: Remaining balance (null when the statement has none).
    remaining_balance: Optional[Decimal] = None
    #: Monthly payment (null when the statement has none).
    monthly_payment: Optional[Decimal] = None
    interest_rate_percent: Optional[Decimal] = None
    #: Slice C — reconstructed original balance (latest balance + the
    #: principal every older statement applied). Null without history.
    original_balance: Optional[Decimal] = None
    #: Slice C — principal the older statements applied (the newest
    #: statement is a snapshot, not a payment, so it contributes nothing).
    paid_to_date_principal: Decimal
    #: Slice C — interest the older statements applied.
    paid_to_date_interest: Decimal
    #: Slice C — the planner's total interest to payoff (null when the
    #: planner cannot run: no positive balance/payment or no rate).
    interest_remaining: Optional[Decimal] = None
    #: Slice C — principal + interest paid so far.
    total_cost_to_date: Decimal
    #: Slice C — every committed statement for the loan.
    statements_on_record: int
    #: Slice C — the planner's payoff month (null when it cannot run).
    payoff_month: Optional[str] = None
    #: Slice C — principal paid over the reconstructed original, one
    #: decimal place (null without an original balance).
    percent_paid: Optional[Decimal] = None


class DebtSummaryResponse(BaseModel):
    """The combined mortgage/debt summary (D6/D13: two loans, two rows)."""

    loans: List[DebtLoanRow]
    total_balance: Decimal
    total_monthly_payment: Decimal
    #: Loans with a known balance or payment (the countable rows).
    loan_count: int
    #: Slice C — combined reconstructed original balance (loans with
    #: history only).
    total_original_balance: Decimal
    #: Slice C — combined principal paid to date.
    total_paid_to_date_principal: Decimal
    #: Slice C — combined interest paid to date.
    total_paid_to_date_interest: Decimal
