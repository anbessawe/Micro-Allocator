"""Accounts backbone service: CRUD, matching and per-account activity.

Deterministic and AI-free (architecturalnotes.md §5.1–§5.2). Account
identity is the trimmed ``(institution, account_number)`` pair; the
account number itself is normalized (D11) so ``"3340 2895 5110"``,
``"3340-2895-5110"`` and ``"334028955110"`` all match one account. All
money math is ``Decimal`` with ROUND_HALF_UP to cents; floats never enter.
"""

from __future__ import annotations

import re
from datetime import date, datetime, UTC
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from api.database import money, parse_decimal
from api.models import (
    Account,
    FinancialInstitution,
    FinancialInstitutionAlias,
    ImportBatch,
    Transaction,
    Transfer,
)
from api.services import process_csv as process_csv_service
from api.schemas import (
    AccountActivityPoint,
    AccountActivityResponse,
    AccountCreate,
    AccountSpec,
    AccountUpdate,
    CashPositionResponse,
    CashPositionRow,
    FinancialInstitutionCreate,
    FinancialInstitutionResponse,
    FinancialInstitutionsResponse,
    TransferRow,
    TransferUpdate,
    TransfersMonthlyResponse,
    TransfersResponse,
)

ZERO = Decimal("0.00")
CENT = Decimal("0.01")

#: Maximum length of a normalized account number (digits/spaces/dashes
#: stripped down to digits only — the comparison token).
_ACCOUNT_NUMBER_MAX_DIGITS = 40

#: Strip everything but digits for the normalized account-number token.
_NON_DIGIT = re.compile(r"\D+")


class AccountConflictError(ValueError):
    """Raised when ``(institution, account_number)`` already exists."""


class AccountNotFoundError(ValueError):
    """Raised when an account id does not exist."""


def _collapse(value: str) -> str:
    """Collapse internal whitespace runs to single spaces and strip ends."""
    return " ".join(value.strip().split())


def normalize_account_number(value: str) -> str:
    """Digits-only comparison token for an account/card number (D11).

    ``"3340 2895 5110"`` / ``"3340-2895-5110"`` / ``"334028955110"`` all
    normalize to ``"334028955110"``. Empty input stays empty (an account
    without a number matches only by institution + label, never by a
    blank number collision).
    """
    digits = _NON_DIGIT.sub("", value)
    return digits[-_ACCOUNT_NUMBER_MAX_DIGITS:] if digits else ""


def _account_key(institution: str, account_number: str) -> Tuple[str, str]:
    """The normalized uniqueness key: collapsed institution + digits."""
    return _collapse(institution).lower(), normalize_account_number(account_number)


# ---------------------------------------------------------------------------
# §12.7zvv: the financial-institution tier (the entity the user thinks of
# as "an account" — Capital One, NFCU, BOA). Alias families fold the name
# variants onto ONE entity, so a statement spelling drift ("NFCU" vs
# "Navy Federal Credit Union") never duplicates the institution.
# ---------------------------------------------------------------------------


class InstitutionNotFoundError(ValueError):
    """Raised when a financial-institution id does not exist."""


def _canonical_key(name: str) -> str:
    """The alias/institution comparison token (collapsed + lowercased)."""
    return _collapse(name).lower()


def list_institutions(db: Session) -> List[FinancialInstitution]:
    """All institution entities, canonical-name order."""
    return list(
        db.scalars(
            select(FinancialInstitution).order_by(
                FinancialInstitution.canonical_name.asc()
            )
        )
    )


def get_institution(db: Session, institution_id: int) -> Optional[FinancialInstitution]:
    """One institution by id, or ``None``."""
    return db.get(FinancialInstitution, institution_id)


def _aliases_of(institution: FinancialInstitution) -> List[str]:
    return [alias.name for alias in institution.aliases]


def institution_response(
    institution: FinancialInstitution,
) -> FinancialInstitutionResponse:
    """The response shape for one institution entity (+ its aliases)."""
    return FinancialInstitutionResponse(
        id=institution.id,
        canonical_name=institution.canonical_name,
        aliases=_aliases_of(institution),
        created_at=institution.created_at,
    )


def list_institution_responses(db: Session) -> FinancialInstitutionsResponse:
    """The institution list response (Banking settings + the forms)."""
    return FinancialInstitutionsResponse(
        institutions=[
            institution_response(institution)
            for institution in list_institutions(db)
        ]
    )


def create_institution(
    db: Session, payload: FinancialInstitutionCreate
) -> FinancialInstitution:
    """Insert one institution (+ its alias variants); commits itself.

    ``ValueError`` on a blank name or a name/alias already claimed by
    ANOTHER entity (the alias uniqueness is global — two institutions
    never share a variant). An existing entity whose canonical name
    already matches is returned as-is (idempotent re-create).
    """
    name = _collapse(payload.canonical_name)
    if not name:
        raise ValueError("Canonical name must not be blank")
    key = _canonical_key(name)
    for institution in list_institutions(db):
        if _canonical_key(institution.canonical_name) == key:
            return institution
        if key in {_canonical_key(alias) for alias in _aliases_of(institution)}:
            raise ValueError(
                f"Name '{name}' is already an alias of '{institution.canonical_name}'"
            )
    for alias in payload.aliases:
        alias_key = _canonical_key(alias)
        if alias_key == key:
            continue
        for institution in list_institutions(db):
            if alias_key in {_canonical_key(a) for a in _aliases_of(institution)}:
                raise ValueError(
                    f"Alias '{alias}' is already claimed by "
                    f"'{institution.canonical_name}'"
                )
    institution = FinancialInstitution(canonical_name=name)
    db.add(institution)
    db.flush()
    for alias in payload.aliases:
        if _canonical_key(alias) == key:
            continue
        db.add(
            FinancialInstitutionAlias(
                name=_collapse(alias), financial_institution_id=institution.id
            )
        )
    db.commit()
    db.refresh(institution)
    return institution


def resolve_institution(
    db: Session, name: str, *, aliases: Optional[List[str]] = None
) -> FinancialInstitution:
    """Resolve a name to its institution entity — alias family or create.

    Deterministic, fail-safe: an exact canonical-name match wins; then an
    alias match (the family's variants); else a NEW entity is created for
    the name (the caller's ``aliases`` ride it). The import path calls
    this so every row of one institution stamps the SAME entity even when
    the statement's spelling drifts.
    """
    cleaned = _collapse(name)
    if not cleaned:
        raise ValueError("Institution name must not be blank")
    key = _canonical_key(cleaned)
    for institution in list_institutions(db):
        if _canonical_key(institution.canonical_name) == key:
            return institution
        if key in {_canonical_key(alias) for alias in _aliases_of(institution)}:
            return institution
    return create_institution(
        db, FinancialInstitutionCreate(canonical_name=cleaned, aliases=aliases or [])
    )


def _list_accounts(db: Session) -> List[Account]:
    return list(
        db.scalars(
            select(Account).order_by(
                Account.kind.asc(), Account.institution.asc(), Account.id.asc()
            )
        )
    )


def list_accounts(db: Session) -> List[Account]:
    """All accounts, grouped-sort order (kind, institution, id)."""
    return _list_accounts(db)


def get_account(db: Session, account_id: int) -> Optional[Account]:
    """One account by id, or ``None``."""
    return db.get(Account, account_id)


def transaction_counts(db: Session) -> Dict[int, int]:
    """Bound-transaction counts per account id (fail-safe on bad rows)."""
    try:
        rows = db.execute(
            select(Transaction.account_id, func.count())
            .where(Transaction.account_id.is_not(None))
            .group_by(Transaction.account_id)
        ).all()
        return {int(account_id): int(count) for account_id, count in rows}
    except Exception:
        return {}


def find_account(
    db: Session, institution: str, account_number: str
) -> Optional[Account]:
    """Match an existing account by normalized ``(institution, number)``.

    The institution match runs through the ENTITY tier (§12.7zvv): the
    string resolves to an institution entity first (alias family or a
    fresh entity), then the normalized ``(entity, number)`` pair keys the
    account. An empty normalized number matches only accounts that ALSO
    have an empty number under the same institution — a blank never
    collides with a numbered account. ``None`` when nothing matches.
    """
    entity = resolve_institution(db, institution)
    key = (entity.id, normalize_account_number(account_number))
    for account in _list_accounts(db):
        if (account.financial_institution_id, normalize_account_number(account.account_number)) == key:
            return account
    return None


#: Kind keywords scanned (case-insensitive) when parsing a statement account
#: label into an :class:`AccountSpec`. The order matters: the first keyword
#: found wins, so "credit card" is checked before "card" and "money market"
#: before "savings".
_ACCOUNT_KIND_KEYWORDS: Tuple[Tuple[str, str], ...] = (
    ("credit card", "credit_card"),
    ("credit", "credit_card"),
    ("savings", "savings"),
    ("shares", "savings"),
    ("money market", "savings"),
    ("checking", "checking"),
    ("card", "credit_card"),
    ("mortgage", "mortgage"),
    ("loan", "mortgage"),
    ("investment", "investment"),
    ("brokerage", "investment"),
    ("401", "investment"),
)

#: §12.7w: the kind-noise words that ride on a bare 16-digit card number
#: without changing its read ("BOA Visa 4400 6600 2720 2802"). Kept only
#: for documentation + the institution-split noise strip.
_KIND_NOISE_RE = re.compile(
    r"\b(?:visa|mastercard|master\s*card|amex|discover|debit|debit\s*card|"
    r"credit\s*card|debit|credit)\b",
    re.IGNORECASE,
)

#: A separator between the institution words and the account kind: a dash
#: (``EveryDay Checking - 7077096985``), an ``account`` word (``NFCU account
#: 1234``), or whitespace before a kind keyword (``NFCU EveryDay Checking``).
_ACCOUNT_SPEC_SPLIT_RE = re.compile(
    r"\s*(?:[-–—]\s*|account\s+(?:number|#|no\.?|number:|#:)?\s*|\s+)"
    r"(?=(credit\s+card|credit|savings|shares|money\s+market|checking|card|"
    r"mortgage|loan|investment|brokerage|401))",
    re.IGNORECASE,
)

#: One or more digit groups joined by single spaces/dashes — the full
#: account number as statements print it (``3340 2895 5110`` /
#: ``4400-6600-2720-2802``). The leading/trailing groups carry 4+ digits so
#: a short run (a year, ``2026``) never anchors a match.
_ACCOUNT_NUMBER_RUN_RE = re.compile(r"\d{4,}(?:[ -]\d+)*(?:[ -]\d{4,})?")


def _looks_like_card_number(label: str) -> bool:
    """§12.7w: does the label look like a bare credit-card account?

    True when the FIRST number run has exactly 16 digits (a card number,
    whatever the grouping — "4400 6600 2720 2802" or "1234-5678-9012-
    3456"). Only reached when no kind keyword matched, so any remaining
    words are the institution ("BOA Visa 4400…" → BOA's card); 10-digit
    runs ("NFCU account") and short runs stay ``other``.
    """
    numbers = _ACCOUNT_NUMBER_RUN_RE.findall(label)
    if not numbers:
        return False
    return len(numbers[0].replace(" ", "").replace("-", "")) == 16


def spec_from_label(label: str) -> Optional[AccountSpec]:
    """Parse one statement account label into an :class:`AccountSpec` (D11).

    Deterministic and fail-safe — returns ``None`` (the label stays unbound)
    when the label is blank or carries no 4+ digit number. Otherwise:

    - ``account_number``: the FIRST number run (4+ digit groups joined by
      single spaces/dashes, e.g. ``3340 2895 5110``), digits only.
    - ``kind``: the first :data:`_ACCOUNT_KIND_KEYWORDS` hit in the label;
      with no keyword, §12.7w's 16-digit heuristic (a label that is *just*
      a 16-digit run — with optional network noise words like ``VISA`` — is
      a card number, not an account number) → ``"credit_card"``; else
      ``"other"``.
    - ``institution``/``label``: the leading text before the kind keyword
      (or before the number when there is no keyword), whitespace-collapsed;
      falls back to the whole label when nothing precedes the number.
      ``label`` is the FULL original label verbatim (capped at 120 chars) so
      the confirmation panel reads exactly like the statement.

    Example: ``"EveryDay Checking - 7077096985"`` → institution
    ``"EveryDay"``, kind ``"checking"``, number ``"7077096985"``.
    """
    collapsed = " ".join(label.strip().split())
    if not collapsed:
        return None
    numbers = _ACCOUNT_NUMBER_RUN_RE.findall(collapsed)
    if not numbers:
        return None
    number = numbers[0]
    kind = "other"
    for keyword, kind_value in _ACCOUNT_KIND_KEYWORDS:
        if re.search(re.escape(keyword), collapsed, re.IGNORECASE):
            kind = kind_value
            break
    if kind == "other" and _looks_like_card_number(collapsed):
        # §12.7w: no kind keyword but the number run is exactly 16 digits —
        # the statement labels a card that way ("4400 6600 2720 2802").
        kind = "credit_card"
    match = _ACCOUNT_SPEC_SPLIT_RE.search(collapsed)
    if match is not None and match.start() > 0:
        institution = collapsed[: match.start()]
    else:
        # No kind keyword split: strip the number run (and any trailing
        # separator) so the institution is the text before the number.
        first = collapsed.find(number)
        institution = collapsed[:first] if first > 0 else collapsed
        institution = institution.rstrip(" -–—:#").strip()
        if not institution:
            institution = collapsed
    # §12.7w: strip the card-network noise words from the institution so a
    # bare card label reads like the bank ("BOA Visa 4400 …" → institution
    # "BOA"); a digits-only label keeps the full label (nothing precedes
    # the number, so institution == label and the strip is a no-op).
    if kind == "credit_card" and institution != collapsed:
        stripped = _KIND_NOISE_RE.sub(" ", institution).strip(" -–—:#").strip()
        stripped = " ".join(stripped.split())
        institution = stripped or institution
    institution = " ".join(institution.split())[:120]
    return AccountSpec(
        institution=institution,
        kind=kind,
        account_number=number,
        label=collapsed[:120],
        display_name="",
    )


def create_account(db: Session, payload: AccountCreate) -> Account:
    """Insert one account; commits itself like every other mutator.

    ``ValueError`` on a blank institution/label; ``AccountConflictError``
    (router → 409) when the normalized ``(institution, account_number)``
    pair already exists. The rate is quantized to 4 decimal places.

    §12.7zvv: the institution string resolves to an ENTITY (alias family
    or a fresh one) — ``payload.financial_institution_id`` wins when the
    caller resolved one (the import path), else the string's entity. The
    account's ``institution`` column stays the denormalized display cache
    of the entity's canonical name.
    """
    institution = _collapse(payload.institution)
    label = _collapse(payload.label)
    if not institution:
        raise ValueError("Institution must not be blank")
    if not label:
        raise ValueError("Label must not be blank")
    entity = (
        db.get(FinancialInstitution, payload.financial_institution_id)
        if payload.financial_institution_id is not None
        else None
    )
    if entity is None:
        entity = resolve_institution(db, institution)
    number = normalize_account_number(payload.account_number)
    if find_account(db, entity.canonical_name, number) is not None:
        raise AccountConflictError(
            f"An account for '{entity.canonical_name}' number '{number or '—'}' already exists"
        )
    rate: Optional[Decimal] = None
    if payload.interest_rate_percent is not None:
        rate = parse_decimal(payload.interest_rate_percent, field="interest_rate_percent").quantize(
            Decimal("0.0001"), rounding=ROUND_HALF_UP
        )
    account = Account(
        financial_institution_id=entity.id,
        institution=entity.canonical_name,
        kind=payload.kind,
        account_number=number,
        label=label,
        display_name=_collapse(payload.display_name),
        is_asset=payload.is_asset,
        interest_rate_percent=rate,
        lender=_collapse(payload.lender),
        loan_number=_collapse(payload.loan_number),
        notes=_collapse(payload.notes),
    )
    db.add(account)
    db.commit()
    db.refresh(account)
    return account


def update_account(
    db: Session, account_id: int, payload: AccountUpdate
) -> Account:
    """Apply one partial update; ``AccountNotFoundError`` when missing.

    At least one field must be provided. Re-keying (institution/number)
    re-checks the normalized uniqueness against the other accounts.
    """
    account = db.get(Account, account_id)
    if account is None:
        raise AccountNotFoundError("Account not found")
    fields = payload.model_dump(exclude_unset=True)
    if not fields:
        raise ValueError("Provide at least one field to update")
    for name, value in fields.items():
        if value is None:
            continue
        if name == "interest_rate_percent":
            setattr(
                account,
                name,
                parse_decimal(value, field="interest_rate_percent").quantize(
                    Decimal("0.0001"), rounding=ROUND_HALF_UP
                ),
            )
        elif name in (
            "institution",
            "label",
            "display_name",
            "lender",
            "loan_number",
            "notes",
            "account_number",
        ):
            setattr(account, name, _collapse(str(value)))
        else:
            setattr(account, name, value)
    # Slice A (§12.7l): the manual balance override. ``exclude_unset``
    # means an explicit ``"balance": null`` clears the pair while an
    # absent key leaves it untouched — ``value is None`` above skipped
    # both, so this branch runs only for a key that was actually sent.
    if "balance" in fields:
        if fields["balance"] is None:
            account.balance = None
            account.balance_as_of = None
        else:
            account.balance = money(
                parse_decimal(fields["balance"], field="balance"), field="balance"
            )
            account.balance_as_of = payload.balance_as_of or date.today()
    institution = account.institution
    number = account.account_number
    # §12.7zvv: an explicit re-point (financial_institution_id) or an
    # institution-string edit re-resolves the entity; the denormalized
    # ``institution`` cache stays in sync with the entity's canonical name.
    if payload.financial_institution_id is not None:
        entity = db.get(FinancialInstitution, payload.financial_institution_id)
        if entity is None:
            raise InstitutionNotFoundError(
                f"Financial institution not found: {payload.financial_institution_id}"
            )
        account.financial_institution_id = entity.id
        account.institution = entity.canonical_name
        institution = entity.canonical_name
    elif "institution" in fields:
        entity = resolve_institution(db, institution)
        account.financial_institution_id = entity.id
        account.institution = entity.canonical_name
    for existing in _list_accounts(db):
        if existing.id == account.id:
            continue
        if existing.financial_institution_id == account.financial_institution_id and (
            normalize_account_number(existing.account_number)
            == normalize_account_number(number)
        ):
            raise AccountConflictError(
                f"An account for '{institution}' number '{number or '—'}' already exists"
            )
    account.updated_at = datetime.now(UTC)
    db.commit()
    db.refresh(account)
    return account


def delete_account(db: Session, account_id: int) -> bool:
    """Delete one account, unbinding its transactions; ``False`` missing.

    S2: a transfer that referenced this account keeps its legs but loses
    the deleted side (``from_account_id``/``to_account_id`` become ``None``
    — the row survives so the pair link stays intact for the backfill).
    """
    account = db.get(Account, account_id)
    if account is None:
        return False
    transactions = db.scalars(
        select(Transaction).where(Transaction.account_id == account_id)
    ).all()
    for transaction in transactions:
        transaction.account_id = None
    transfers = db.scalars(
        select(Transfer).where(
            (Transfer.from_account_id == account_id)
            | (Transfer.to_account_id == account_id)
        )
    ).all()
    for transfer in transfers:
        if transfer.from_account_id == account_id:
            transfer.from_account_id = None
        if transfer.to_account_id == account_id:
            transfer.to_account_id = None
    db.delete(account)
    db.commit()
    return True


def bind_transactions(
    db: Session, account_id: int, import_batch_id: Optional[int] = None
) -> int:
    """Bind unbound transactions to one account; returns the bound count.

    With ``import_batch_id`` only that batch's rows bind; without it every
    currently-unbound row binds. ``AccountNotFoundError`` when the account
    is missing; commits itself. §12.7zvv: binding also stamps the row's
    ``financial_institution_id`` from the bound account's institution.
    """
    account = db.get(Account, account_id)
    if account is None:
        raise AccountNotFoundError("Account not found")
    stmt = select(Transaction).where(Transaction.account_id.is_(None))
    if import_batch_id is not None:
        stmt = stmt.where(Transaction.import_batch_id == import_batch_id)
    transactions = db.scalars(stmt).all()
    for transaction in transactions:
        transaction.account_id = account_id
        transaction.financial_institution_id = account.financial_institution_id
    db.commit()
    return len(transactions)


def cash_position(db: Session) -> CashPositionResponse:
    """The true cash view: every asset account's stored balance (A).

    Deterministic and Decimal-only. Rows cover every ``is_asset`` account
    (a null ``balance`` means no statement or manual entry has recorded
    one yet); ``total`` sums the recorded balances; ``suggested_starting_cash``
    is the same total so the Overall settings can adopt real money instead
    of the 0.00 default (which made the dip alerts project phantom
    negative months). Non-asset accounts (credit cards excluded from the
    cash side) are omitted.
    """
    rows: List[CashPositionRow] = []
    total = ZERO
    for account in _list_accounts(db):
        if not account.is_asset:
            continue
        balance: Optional[Decimal] = None
        if account.balance is not None:
            balance = money(
                parse_decimal(account.balance, field="balance"), field="balance"
            )
            total += balance
        rows.append(
            CashPositionRow(
                account_id=account.id,
                label=account.label,
                display_name=account.display_name,
                institution=account.institution,
                kind=account.kind,
                balance=balance,
                balance_as_of=account.balance_as_of,
            )
        )
    return CashPositionResponse(
        rows=rows,
        total=money(total, field="total"),
        suggested_starting_cash=money(total, field="suggested_starting_cash"),
    )


def _month_label(moment: datetime) -> str:
    return f"{moment.year:04d}-{moment.month:02d}"


def account_activity(
    db: Session, account_id: int, *, months: int = 12
) -> AccountActivityResponse:
    """Monthly in/out series for one account plus unbound-transaction stats.

    Deterministic aggregation over ``Transaction.amount`` signs: positive =
    inflow, negative = outflow (magnitude). Months are calendar months in
    ``YYYY-MM`` ascending order covering every month that has a row (up to
    the most recent ``months`` months). The unbound stats count transactions
    with no ``account_id`` at all (the backfill surface, §7 of the notes).
    """
    account = db.get(Account, account_id)
    if account is None:
        raise AccountNotFoundError("Account not found")
    if months < 1 or months > 120:
        raise ValueError("Months must be between 1 and 120")

    aggregates: Dict[str, Dict[str, Any]] = {}
    total_inflow = ZERO
    total_outflow = ZERO
    for transaction in db.scalars(
        select(Transaction).where(Transaction.account_id == account_id)
    ).all():
        amount = money(parse_decimal(transaction.amount, field="amount"), field="amount")
        moment = transaction.date
        key = _month_label(moment)
        bucket = aggregates.setdefault(
            key, {"inflow": ZERO, "outflow": ZERO, "count": 0}
        )
        if amount >= ZERO:
            bucket["inflow"] += amount
            total_inflow += amount
        else:
            bucket["outflow"] += -amount
            total_outflow += -amount
        bucket["count"] += 1

    ordered_keys = sorted(aggregates)[-months:]
    points = [
        AccountActivityPoint(
            month=key,
            inflow=money(aggregates[key]["inflow"], field="inflow"),
            outflow=money(aggregates[key]["outflow"], field="outflow"),
            net=money(
                aggregates[key]["inflow"] - aggregates[key]["outflow"], field="net"
            ),
            transaction_count=aggregates[key]["count"],
        )
        for key in ordered_keys
    ]

    unbound_count = 0
    unbound_inflow = ZERO
    unbound_outflow = ZERO
    for transaction in db.scalars(
        select(Transaction).where(Transaction.account_id.is_(None))
    ).all():
        amount = money(parse_decimal(transaction.amount, field="amount"), field="amount")
        unbound_count += 1
        if amount >= ZERO:
            unbound_inflow += amount
        else:
            unbound_outflow += -amount

    return AccountActivityResponse(
        account=account,
        months=points,
        total_inflow=money(total_inflow, field="total_inflow"),
        total_outflow=money(total_outflow, field="total_outflow"),
        total_net=money(total_inflow - total_outflow, field="total_net"),
        unbound_transaction_count=unbound_count,
        unbound_inflow=money(unbound_inflow, field="unbound_inflow"),
        unbound_outflow=money(unbound_outflow, field="unbound_outflow"),
    )


def batch_account_labels(db: Session) -> List[str]:
    """Distinct account labels from committed import batches (backfill seed).

    Used by the S1 backfill surface: the Banking settings view lists these
    so the user can create/bind accounts for historical batches.
    """
    labels: List[str] = []
    for batch in db.scalars(
        select(ImportBatch).order_by(ImportBatch.created_at.asc(), ImportBatch.id.asc())
    ).all():
        label = _collapse(batch.account)
        if label and label not in labels:
            labels.append(label)
    return labels


def _account_label(account: Optional[Account]) -> str:
    """Display label for a transfer side ("" when the account is missing).

    Precedence: ``display_name`` (the user's chosen name — this is what
    makes transfers read "Capital One → Navy Federal"), then ``label``,
    then ``institution + number``, then the institution alone.
    """
    if account is None:
        return ""
    display_name = _collapse(account.display_name)
    if display_name != "":
        return display_name
    label = _collapse(account.label)
    if label != "":
        return label
    institution = _collapse(account.institution)
    number = _collapse(account.account_number)
    if number != "":
        return f"{institution} {number}" if institution else number
    return institution


def update_transfer(
    db: Session, transfer_id: int, payload: TransferUpdate
) -> Transfer:
    """Apply one partial edit to a transfer; ``AccountNotFoundError`` missing.

    The Banking-settings repair surface for the flagged reconciliation
    rows. Semantics (mirroring ``pair_legs``'s conventions):

    - ``outflow_leg_id`` re-links the money-LEAVING leg (the negative
      one) — its ``account_id`` becomes ``from_account_id`` unless the
      payload also names one; ``direction`` becomes ``"outflow"``.
    - ``inflow_leg_id`` re-links the money-ARRIVING leg — same rule for
      ``to_account_id``; ``direction`` becomes ``"inflow"``.
    - ``None`` on a leg id UNLINKS that leg (``transfer_pair_id``/
      ``direction`` cleared) without touching the other side.
    - ``amount`` (when given) must match the outflow leg's magnitude
      once the legs are settled — a mismatch is a ``ValueError`` (400).
    - ``from_account_id``/``to_account_id`` validate against existing
      accounts; ``note`` collapses whitespace.

    The transfer date follows the outflow leg when one is provided
    (``pair_legs`` stores the outflow leg's date) unless
    ``transfer_date`` is given.
    """
    transfer = db.get(Transfer, transfer_id)
    if transfer is None:
        raise AccountNotFoundError("Transfer not found")

    fields = payload.model_dump(exclude_unset=True)
    if not fields:
        raise ValueError("Provide at least one field to update")

    outflow_leg: Optional[Transaction] = None
    inflow_leg: Optional[Transaction] = None
    if "outflow_leg_id" in fields:
        # Unlink every leg currently stamped to this transfer FIRST — a
        # re-link must detach the stale leg(s) (including surplus legs
        # the importer or a data-fix stamped on the pair, whatever their
        # ``direction``) before stamping the new one.
        for leg in db.scalars(
            select(Transaction).where(
                Transaction.transfer_pair_id == transfer_id
            )
        ).all():
            leg.transfer_pair_id = None
            leg.direction = "transfer"
        if payload.outflow_leg_id is not None:
            outflow_leg = db.get(Transaction, payload.outflow_leg_id)
            if outflow_leg is None:
                raise AccountNotFoundError("Outflow leg not found")
            if outflow_leg.transfer_pair_id is not None and outflow_leg.transfer_pair_id != transfer_id:
                raise ValueError(
                    "The outflow leg already belongs to another transfer"
                )

    if "inflow_leg_id" in fields:
        for leg in db.scalars(
            select(Transaction).where(
                Transaction.transfer_pair_id == transfer_id
            )
        ).all():
            leg.transfer_pair_id = None
            leg.direction = "transfer"
        if payload.inflow_leg_id is not None:
            inflow_leg = db.get(Transaction, payload.inflow_leg_id)
            if inflow_leg is None:
                raise AccountNotFoundError("Inflow leg not found")
            if inflow_leg.transfer_pair_id is not None and inflow_leg.transfer_pair_id != transfer_id:
                raise ValueError(
                    "The inflow leg already belongs to another transfer"
                )

    if outflow_leg is not None and inflow_leg is not None and outflow_leg.id == inflow_leg.id:
        raise ValueError("The outflow and inflow legs must differ")

    # Sides: an explicit account id wins; otherwise derive from the legs.
    if "from_account_id" in fields:
        if payload.from_account_id is not None:
            if db.get(Account, payload.from_account_id) is None:
                raise AccountNotFoundError("From account not found")
            transfer.from_account_id = payload.from_account_id
        elif outflow_leg is not None:
            transfer.from_account_id = outflow_leg.account_id
        elif "outflow_leg_id" not in fields:
            # Only unbind the side when the payload did not re-link a leg
            # (a leg-only edit keeps the bound side untouched).
            transfer.from_account_id = None
    elif outflow_leg is not None and outflow_leg.account_id is not None:
        transfer.from_account_id = outflow_leg.account_id

    if "to_account_id" in fields:
        if payload.to_account_id is not None:
            if db.get(Account, payload.to_account_id) is None:
                raise AccountNotFoundError("To account not found")
            transfer.to_account_id = payload.to_account_id
        elif inflow_leg is not None:
            transfer.to_account_id = inflow_leg.account_id
        elif "inflow_leg_id" not in fields:
            # Only unbind the side when the payload did not re-link a leg
            # (a leg-only edit keeps the bound side untouched).
            transfer.to_account_id = None
    elif inflow_leg is not None and inflow_leg.account_id is not None:
        transfer.to_account_id = inflow_leg.account_id

    # Legs: stamp pair id + direction; the date follows the outflow leg.
    if outflow_leg is not None:
        outflow_leg.transfer_pair_id = transfer_id
        outflow_leg.direction = "outflow"
        if "transfer_date" not in fields:
            transfer.transfer_date = outflow_leg.date
    if inflow_leg is not None:
        inflow_leg.transfer_pair_id = transfer_id
        inflow_leg.direction = "inflow"

    # Amount: explicit value wins, else the outflow leg's magnitude.
    if "amount" in fields:
        amount = money(payload.amount, field="amount")
        if outflow_leg is not None:
            leg_magnitude = abs(
                money(parse_decimal(outflow_leg.amount, field="amount"), field="amount")
            )
            if amount != leg_magnitude:
                raise ValueError(
                    f"Transfer amount {amount} does not match the outflow "
                    f"leg's {leg_magnitude}"
                )
        transfer.amount = amount
    elif outflow_leg is not None:
        transfer.amount = abs(
            money(parse_decimal(outflow_leg.amount, field="amount"), field="amount")
        )

    if "transfer_date" in fields and payload.transfer_date is not None:
        transfer.transfer_date = payload.transfer_date
    if "note" in fields and payload.note is not None:
        transfer.note = _collapse(payload.note)

    db.commit()
    db.refresh(transfer)
    return transfer


def delete_transfer(db: Session, transfer_id: int) -> bool:
    """Delete one transfer row; unlink (don't delete) its legs.

    The legs survive as standalone transfer rows (``direction`` resets
    to ``"transfer"`` so the Banking-settings backfill can re-pair
    them); ``False`` when the transfer is missing.
    """
    transfer = db.get(Transfer, transfer_id)
    if transfer is None:
        return False
    for leg in db.scalars(
        select(Transaction).where(Transaction.transfer_pair_id == transfer_id)
    ).all():
        leg.transfer_pair_id = None
        leg.direction = "transfer"
    db.delete(transfer)
    db.commit()
    return True


def purge_orphan_transfers(db: Session) -> int:
    """Delete every legless Transfer row (§12.7zk ghost sweep).

    Delegates to the imports service's sweep (the same one the reset
    script and the batch revert use): a Transfer whose legs are all gone
    is an orphan — it has no account sides to bind and the
    Banking-settings backfill can never complete it. Returns the number
    of Transfer rows removed.
    """
    return process_csv_service.purge_orphan_transfers(db)


def transfers_ledger(db: Session) -> TransfersResponse:
    """The transfer ledger for the Banking report tab (S2 / §5.1 / D2).

    One row per :class:`~api.models.Transfer` (a pair counts once — D2),
    newest first. The from/to sides are the account labels of the transfer's
    ``from_account_id``/``to_account_id`` ("" while a side is unbound —
    the Banking-settings backfill pairs the surplus legs). ``note`` is the
    leg description the importer stored; ``partially_bound`` flags a
    transfer missing either account side.
    """
    transfers = list(
        db.scalars(
            select(Transfer).order_by(
                Transfer.transfer_date.desc(), Transfer.id.desc()
            )
        ).all()
    )
    labels: Dict[int, str] = {
        account.id: _account_label(account) for account in _list_accounts(db)
    }
    total = ZERO
    rows: List[TransferRow] = []
    for transfer in transfers:
        amount = money(
            parse_decimal(transfer.amount, field="transfers.amount"),
            field="transfers.amount",
        )
        total += amount
        from_label = labels.get(transfer.from_account_id, "")
        to_label = labels.get(transfer.to_account_id, "")
        rows.append(
            TransferRow(
                id=transfer.id,
                transfer_date=transfer.transfer_date,
                amount=amount,
                from_account_id=transfer.from_account_id,
                to_account_id=transfer.to_account_id,
                from_label=from_label,
                to_label=to_label,
                note=_collapse(transfer.note),
                partially_bound=(
                    transfer.from_account_id is None
                    or transfer.to_account_id is None
                ),
            )
        )
    return TransfersResponse(
        transfers=rows,
        total_transfers=money(total, field="transfers.total"),
        transfer_count=len(rows),
    )


def transfers_monthly(db: Session) -> TransfersMonthlyResponse:
    """§12.7zl: the monthly transfer totals — the internal-flow chart.

    One point per calendar month from the first to the last transfer
    (zeros included, so the x-axis is continuous). A pair counts once
    (the Transfer row is one row — D2).
    """
    transfers = list(db.scalars(select(Transfer)).all())
    if not transfers:
        return TransfersMonthlyResponse(
            months=[], total_transfers=money(ZERO, field="transfers.total")
        )
    monthly: Dict[str, Decimal] = {}
    for transfer in transfers:
        key = f"{transfer.transfer_date.year:04d}-{transfer.transfer_date.month:02d}"
        monthly[key] = monthly.get(key, ZERO) + money(
            parse_decimal(transfer.amount, field="transfers.amount"),
            field="transfers.amount",
        )
    ordered = sorted(monthly)
    # Fill every month between the first and the last (zeros included):
    # the chart's x-axis stays continuous across a quiet month.
    first_year, first_month = (int(part) for part in ordered[0].split("-"))
    last_year, last_month = (int(part) for part in ordered[-1].split("-"))
    points: List[Dict[str, Any]] = []
    year, month = first_year, first_month
    while (year, month) <= (last_year, last_month):
        key = f"{year:04d}-{month:02d}"
        points.append(
            {"month": key, "amount": money(monthly.get(key, ZERO), field="transfers.amount")}
        )
        month += 1
        if month > 12:
            month = 1
            year += 1
    total = money(sum(monthly.values(), ZERO), field="transfers.total")
    return TransfersMonthlyResponse(
        months=points, total_transfers=total
    )
