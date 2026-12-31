"""CSV bank imports: parse, preview, plan, commit + the batch history.

§12.7zzz19: the RULE family (the alias store, the category-resolution
chain, the merchant-rule CRUD + re-run engine and the AI
propose/accept gate) moved to :mod:`api.services.csv_rules` — this
module keeps the CSV parse/mapping helpers, the preview/plan/commit
pipeline and the batch history, and RE-EXPORTS the rule family's
public surface at the bottom (the router + the documents bridge keep
``process_csv_service.<name>`` working unchanged).
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, UTC
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Dict, List, Literal, Optional, Sequence, Tuple

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from api.database import money, parse_decimal
from api.models import (
    Account,
    FinancialCategory,
    ImportBatch,
    IncomeSource,
    MerchantRule,
    Transaction,
    Transfer,
)
from api.schemas import (
    MAX_IMPORT_ROWS,
    AccountResponse,
    AiCategorySuggestion,
    ImportCommitRequest,
    ImportCommitResult,
    ImportCommitRow,
    ImportMapping,
    ImportPreviewRequest,
    ImportPreviewResponse,
    ImportPreviewRow,
    ImportProcessRequest,
    ImportProcessResponse,
    ProcessedRow,
)
from api import vocabulary
from api.services import derive
from api.services import accounts as accounts_service
from api.services.incomes import delete_allocations_for_transaction as _delete_allocations

#: §12.7zzz: the import pipeline's stage spine — the identity chain (step
#: 5) + the staged-row classifier (step 6) live in ``api/pipeline``; this
#: module keeps the CSV-specific loaders (the mapping resolution) and
#: delegates the shared stages + the rule family to ``csv_rules``. Lazy-
#: friendly: the spine imports NOTHING from this module at module level
#: (its own cycle rule).
from api.pipeline import classify as pipeline_classify
from api.pipeline import identity as pipeline_identity


ZERO = Decimal("0.00")
CENT = Decimal("0.01")
IMPORT_SOURCE = "CSV Import"
#: Source label for transactions committed through the bank-statement
#: document path (``api.services.process_doc._commit_bank``), which shares the
#: CSV importer's preview/commit plumbing but must stay distinguishable.
STATEMENT_IMPORT_SOURCE = "Statement Import"

_DATE_FORMATS: Tuple[str, ...] = (
    "%Y-%m-%d",
    "%Y/%m/%d",
    "%m/%d/%Y",
    "%m/%d/%y",
    "%m-%d-%Y",
)
_HASH_WHITESPACE = re.compile(r"\s+")


#: ``FinancialCategory.name`` is capped at 80 characters; proposed new
#: category names are truncated to this limit.
CATEGORY_NAME_MAX_LENGTH = 80



def _normalize_header(value: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", value.strip().lower()).split())


def _collapse(text: str) -> str:
    return " ".join(text.strip().split())



def _parse_date(raw: str) -> Optional[date]:
    """Parse a statement date (US month-first) into a calendar date."""
    text = raw.strip().strip('"').strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text).date()
    except ValueError:
        pass
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _parse_amount(raw: str) -> Optional[Decimal]:
    """Parse a money cell into a cent-quantized Decimal (None when invalid)."""
    text = raw.strip().strip('"').strip()
    if not text:
        return None
    negative = text.startswith("(") and text.endswith(")")
    if negative:
        text = text[1:-1].strip()
    text = text.replace("$", "").replace(",", "").replace(" ", "")
    if text.endswith("-"):
        negative = True
        text = text[:-1]
    if not text:
        return None
    try:
        value = Decimal(text)
    except InvalidOperation:
        return None
    if not value.is_finite():
        return None
    if negative:
        value = -value
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def _read_csv(csv_text: str) -> Tuple[List[str], List[Tuple[int, Dict[str, str]]]]:
    """Parse CSV text into a header list and (line_number, values) rows."""
    sample = csv_text[:4096]
    delimiter = ","
    try:
        delimiter = csv.Sniffer().sniff(sample, delimiters=",;\t").delimiter
    except csv.Error:
        delimiter = ","
    reader = csv.reader(io.StringIO(csv_text), delimiter=delimiter)
    try:
        raw_header = next(reader)
    except StopIteration as exc:
        raise ValueError("CSV file is empty") from exc
    except csv.Error as exc:
        raise ValueError(f"CSV could not be parsed: {exc}") from exc
    headers = [cell.strip() for cell in raw_header]
    while headers and headers[-1] == "":
        headers.pop()
    if not headers:
        raise ValueError("CSV header row is empty")
    if any(not header for header in headers):
        raise ValueError("CSV header contains a blank column name")
    lowered = [header.lower() for header in headers]
    if len(set(lowered)) != len(lowered):
        raise ValueError("CSV header names must be unique")

    rows: List[Tuple[int, Dict[str, str]]] = []
    try:
        for line_number, raw in enumerate(reader, start=2):
            if not any(cell.strip() for cell in raw):
                continue
            values = {
                header: (raw[index].strip() if index < len(raw) else "")
                for index, header in enumerate(headers)
            }
            rows.append((line_number, values))
            if len(rows) > MAX_IMPORT_ROWS:
                raise ValueError(
                    f"CSV has more than {MAX_IMPORT_ROWS} data rows"
                )
    except csv.Error as exc:
        raise ValueError(f"CSV could not be parsed: {exc}") from exc
    if not rows:
        raise ValueError("CSV has no data rows")
    return headers, rows


_DATE_HINTS = ("date", "posted", "post date", "transaction date", "value date")
_DESCRIPTION_HINTS = (
    "description",
    "payee",
    "merchant",
    "memo",
    "details",
    "narrative",
    "name",
)
_AMOUNT_HINTS = ("amount", "transaction amount", "value")
_DEBIT_HINTS = ("debit", "withdrawal", "withdrawals", "money out", "outflow")
_CREDIT_HINTS = ("credit", "deposit", "deposits", "money in", "inflow")
_CATEGORY_HINTS = ("category", "budget category")


def _find_header(
    headers: Sequence[str], hints: Sequence[str], used: set[str]
) -> Optional[str]:
    normalized = {header: _normalize_header(header) for header in headers}
    for hint in hints:
        for header, norm in normalized.items():
            if header not in used and norm == hint:
                return header
    for hint in hints:
        for header, norm in normalized.items():
            if header not in used and hint in norm:
                return header
    return None


def _resolve_column(
    headers: Sequence[str], value: Optional[str], field: str
) -> Optional[str]:
    """Match a requested/auto column name to the actual CSV header."""
    if value is None:
        return None
    normalized = _normalize_header(value)
    for header in headers:
        if header == value or _normalize_header(header) == normalized:
            return header
    raise ValueError(f"Mapping for '{field}' references unknown column '{value}'")


def _resolve_mapping(
    headers: Sequence[str], supplied: Optional[ImportMapping]
) -> Dict[str, Optional[str]]:
    resolved: Dict[str, Optional[str]] = {
        "date": None,
        "description": None,
        "amount": None,
        "debit": None,
        "credit": None,
        "category": None,
    }
    used: set[str] = set()

    def claim(field: str) -> Optional[str]:
        column = _resolve_column(headers, _supplied_value(supplied, field), field)
        if column is not None:
            used.add(column)
        return column

    resolved["date"] = claim("date")
    resolved["description"] = claim("description")
    resolved["amount"] = claim("amount")
    resolved["debit"] = claim("debit")
    resolved["credit"] = claim("credit")
    resolved["category"] = claim("category")

    if resolved["date"] is None:
        resolved["date"] = _find_header(headers, _DATE_HINTS, used)
        if resolved["date"] is not None:
            used.add(resolved["date"])
    if resolved["description"] is None:
        resolved["description"] = _find_header(headers, _DESCRIPTION_HINTS, used)
        if resolved["description"] is not None:
            used.add(resolved["description"])

    has_explicit_split = (
        supplied is not None
        and (supplied.debit is not None or supplied.credit is not None)
        and supplied.amount is None
    )
    if resolved["amount"] is None and not has_explicit_split:
        resolved["amount"] = _find_header(headers, _AMOUNT_HINTS, used)
        if resolved["amount"] is not None:
            used.add(resolved["amount"])
    if resolved["amount"] is None:
        if resolved["debit"] is None:
            resolved["debit"] = _find_header(headers, _DEBIT_HINTS, used)
            if resolved["debit"] is not None:
                used.add(resolved["debit"])
        if resolved["credit"] is None:
            resolved["credit"] = _find_header(headers, _CREDIT_HINTS, used)
            if resolved["credit"] is not None:
                used.add(resolved["credit"])
    if resolved["category"] is None:
        resolved["category"] = _find_header(headers, _CATEGORY_HINTS, used)
        if resolved["category"] is not None:
            used.add(resolved["category"])

    if resolved["date"] is None:
        raise ValueError("Could not identify a date column; pass mapping.date")
    if resolved["description"] is None:
        raise ValueError(
            "Could not identify a description column; pass mapping.description"
        )
    if (
        resolved["amount"] is None
        and resolved["debit"] is None
        and resolved["credit"] is None
    ):
        raise ValueError(
            "Could not identify an amount (or debit/credit) column; pass mapping"
        )
    if resolved["amount"] is not None and (
        resolved["debit"] is not None or resolved["credit"] is not None
    ):
        raise ValueError("Pass either mapping.amount or debit/credit, not both")
    return resolved


def _supplied_value(supplied: Optional[ImportMapping], field: str) -> Optional[str]:
    """Read a mapping field from an optional supplied mapping."""
    if supplied is None:
        return None
    value: Optional[str] = getattr(supplied, field)
    return value.strip() if isinstance(value, str) and value.strip() else None


# §12.7zzz5: the label-normalization family (``normalize_category_label`` /
# ``squash_label`` / ``category_alias_key`` + ``CATEGORY_STOPWORDS``) moved
# to :mod:`api.vocabulary` — the pure home. This module re-exports them so
# the category chain's call sites stay valid.
normalize_category_label = vocabulary.normalize_category_label
squash_label = vocabulary.squash_label
category_alias_key = vocabulary.category_alias_key
CATEGORY_STOPWORDS = vocabulary.CATEGORY_STOPWORDS



def _category_bucket_map(db: Session) -> Dict[str, str]:
    """§12.7zo: category name → main bucket (deposit/payment/loan).

    The unbound fallback for the import-time transaction tag; a legacy
    row without a bucket reads ``"payment"`` (the column default).
    """
    rows = db.scalars(select(FinancialCategory)).all()
    return {row.name: str(row.bucket or "payment") for row in rows}



def import_hash(
    account_key: str, day: date, amount: Decimal, description: str
) -> str:
    """Deterministic content hash used to detect previously imported rows.

    §12.7zzz23 (the dedupe fix): the account component is the import's
    STABLE account identity — :func:`api.pipeline.identity.account_identity_key`
    resolves the statement/CSV label to ``acct:<id>`` when it names an
    existing account, else the whitespace-collapsed label (the escape
    hatch). A label TEXT flip that resolves to the same account therefore
    hashes identically and the re-import dedupes; the hash itself is the
    same content hash (date + quantized amount + collapsed description).
    """
    normalized_description = _HASH_WHITESPACE.sub(" ", description.strip())
    payload = "|".join(
        [
            account_key.strip().lower(),
            day.isoformat(),
            format(amount.quantize(CENT, rounding=ROUND_HALF_UP), "f"),
            normalized_description,
        ]
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _existing_hash_counts(db: Session, hashes: Sequence[str]) -> Dict[str, int]:
    unique = sorted({value for value in hashes if value})
    if not unique:
        return {}
    rows = db.execute(
        select(Transaction.import_hash, func.count())
        .where(Transaction.import_hash.in_(unique))
        .group_by(Transaction.import_hash)
    ).all()
    return {str(hash_value): int(count) for hash_value, count in rows if hash_value}


def _existing_source_echo(
    db: Session, hashes: Sequence[str]
) -> Dict[str, Optional[int]]:
    """§12.7zu: the source id of the recorded row behind each hash.

    The duplicate-echo gap: a re-imported duplicate should show the
    ORIGINAL commit's source (the row the user already bound), not
    "Unassigned". One query over the matching rows; a hash whose rows
    carry no source (or several) echoes ``None``.
    """
    unique = sorted({value for value in hashes if value})
    if not unique:
        return {}
    rows = db.execute(
        select(Transaction.import_hash, Transaction.source_id)
        .where(Transaction.import_hash.in_(unique))
        .order_by(Transaction.id.asc())
    ).all()
    echo: Dict[str, Optional[int]] = {}
    for hash_value, source_id in rows:
        key = str(hash_value)
        if key not in echo:
            echo[key] = source_id
    return echo


def _existing_leg_echo(
    db: Session, hashes: Sequence[str]
) -> Dict[str, Optional[str]]:
    """§12.7zzz20: the recorded direction of the row behind each hash.

    The duplicate-echo gap's LEG half (the source half shipped §12.7zu):
    a re-imported duplicate skips the pairing pass (the commit skips the
    row — its counterpart already carries the pair), so without this echo
    the preview/process grids would show "Unpaired" for a row the
    ORIGINAL commit paired. One query over the matching rows; the first
    recorded row's ``direction`` wins (a hash maps to one account+date+
    amount+description, so the recorded row IS the counterpart's twin);
    a hash whose recorded row carries no direction echoes ``None``.
    """
    unique = sorted({value for value in hashes if value})
    if not unique:
        return {}
    rows = db.execute(
        select(Transaction.import_hash, Transaction.direction)
        .where(Transaction.import_hash.in_(unique))
        .order_by(Transaction.id.asc())
    ).all()
    echo: Dict[str, Optional[str]] = {}
    for hash_value, direction in rows:
        key = str(hash_value)
        if key not in echo:
            echo[key] = direction
    return echo


def _row_amount(
    values: Dict[str, str],
    mapping: Dict[str, Optional[str]],
    errors: List[str],
) -> Optional[Decimal]:
    amount_column = mapping["amount"]
    if amount_column is not None:
        parsed = _parse_amount(values.get(amount_column, ""))
        if parsed is None:
            if values.get(amount_column, "").strip():
                errors.append("Amount could not be parsed")
            else:
                errors.append("Missing amount")
            return None
        if parsed == ZERO:
            errors.append("Transaction amount must not be zero")
            return None
        return parsed

    debit_column = mapping["debit"]
    credit_column = mapping["credit"]
    raw_debit = values.get(debit_column, "") if debit_column else ""
    raw_credit = values.get(credit_column, "") if credit_column else ""
    debit = _parse_amount(raw_debit) if raw_debit.strip() else None
    credit = _parse_amount(raw_credit) if raw_credit.strip() else None
    if debit is None and credit is None:
        if raw_debit.strip():
            errors.append("Debit amount could not be parsed")
        if raw_credit.strip():
            errors.append("Credit amount could not be parsed")
        if not raw_debit.strip() and not raw_credit.strip():
            errors.append("Missing amount")
        return None
    inflow = credit if credit is not None else ZERO
    outflow = abs(debit) if debit is not None else ZERO
    combined = money(inflow - outflow)
    if combined == ZERO:
        errors.append("Transaction amount must not be zero")
        return None
    return combined


@dataclass
class _PreviewDraft:
    line: int
    date: str
    description: str
    amount: str
    category: Optional[str]
    category_source: Literal["bank", "mapped", "new", "rule", "fallback"]
    bank_category: Optional[str]
    row_hash: Optional[str]
    errors: List[str] = field(default_factory=list)
    duplicate: bool = False
    #: §12.7zs: the derive stage's bucket tag (null = untagged).
    bucket: Optional[str] = None
    #: §12.7zs: the derive stage's transfer leg (null = no leg).
    leg: Optional[str] = None
    #: §12.7zs: the derive stage's leg_seeded marker — the preview rows
    #: never carry a user override (the Edit-Selected dialog lives in the
    #: processing stage), so the pairing's derived stamp always applies.
    leg_seeded: bool = False
    #: §12.7zs: the partner line of this row's transfer pair (both legs
    #: carry each other's line); null for unpaired rows.
    leg_partner_line: Optional[int] = None
    #: §12.7zu: the income source the derive stage would bind the row to
    #: (a positive non-transfer row whose family label matches an existing
    #: source); null = Unassigned. For a DUPLICATE row this echoes the
    #: original committed row's source (the duplicate-echo gap).
    source_id: Optional[int] = None
    #: Slice 23 (the consolidation): the preview's matched account id —
    #: the flag gate's ``account`` cell reads it; null = unbound. Set in
    #: the derive pass (the preview's own resolution runs before it).
    account_id: Optional[int] = None


def preview_import(db: Session, payload: ImportPreviewRequest) -> ImportPreviewResponse:
    """Parse a CSV into validated preview rows with categories and dup flags."""
    headers, raw_rows = _read_csv(payload.csv_text)
    mapping = _resolve_mapping(headers, payload.mapping)
    categories = _category_map(db)
    warnings: List[str] = []
    drafts: List[_PreviewDraft] = []
    hashes: List[str] = []
    # §12.7zzz23 (the dedupe fix): the account identity key resolved ONCE
    # per import — the label's stable identity (``acct:<id>`` when it names
    # an existing account, else the collapsed label). The per-row hash keys
    # on it, so a label TEXT flip that resolves to the same account dedupes.
    account_key = pipeline_identity.account_identity_key(db, payload.account)
    # Load merchant rules once so the per-row suggestion does not re-query
    # them for every CSV row.
    rules = list(db.scalars(select(MerchantRule)).all())
    # Bank-category aliases follow the same once-per-preview pattern; a bad
    # alias blob degrades to no aliases instead of failing the preview.
    try:
        aliases = get_category_aliases(db)
    except Exception:
        aliases = {}
    # Transfer-category names load once per preview (S2 detection path).
    transfers = _transfer_categories(db)
    sign_agnostic_names = _sign_agnostic_names(db)

    for line_number, values in raw_rows:
        errors: List[str] = []
        day = _parse_date(values.get(mapping["date"] or "", ""))
        if day is None:
            errors.append("Invalid or missing date")
        description = _collapse(values.get(mapping["description"] or "", ""))
        if not description:
            errors.append("Missing description")
        amount = _row_amount(values, mapping, errors)
        category: Optional[str] = None
        category_source: Literal["bank", "mapped", "new", "rule", "fallback"] = (
            "fallback"
        )
        row_bank_category: Optional[str] = None
        row_hash: Optional[str] = None
        if day is not None and amount is not None and description:
            bank_category = (
                values.get(mapping["category"] or "", "").strip()
                if mapping["category"]
                else ""
            )
            row_bank_category = bank_category or None
            category, category_source = _suggest_category(
                db,
                categories,
                description,
                bank_category,
                amount,
                rules=rules,
                aliases=aliases,
                transfer_names=transfers,
                sign_agnostic_names=sign_agnostic_names,
            )
            row_hash = import_hash(account_key, day, amount, description)
            hashes.append(row_hash)
            if category is None:
                errors.append("No category could be suggested")
        drafts.append(
            _PreviewDraft(
                line=line_number,
                date=day.isoformat() if day is not None else "",
                description=description,
                amount=format(amount, "f") if amount is not None else "",
                category=category,
                category_source=category_source,
                bank_category=row_bank_category,
                row_hash=row_hash,
                errors=errors,
            )
        )

    existing = _existing_hash_counts(db, hashes)
    seen: Counter[str] = Counter()
    # §12.7zs: the derive stage runs over the preview rows too — the same
    # bucket tag + transfer-leg algorithm the commit/plan run (one
    # implementation, ``api.services.derive``), so the preview grid shows
    # the derived bucket + leg BEFORE the user processes anything. The
    # matched account (the preview's own resolution) feeds the bucket tag;
    # the pairing only needs the transfer-category rows.
    preview_account = _match_preview_account(db, payload.account)
    category_buckets = _category_bucket_map(db)
    # §12.7zu: the source derivation — the SAME family-label normalization
    # the suggestions panel uses, over the loaded sources. A positive
    # non-transfer row whose family label matches an existing source gets
    # that source; everything else stays Unassigned.
    income_sources = list(db.scalars(select(IncomeSource)).all())
    source_echo = _existing_source_echo(db, hashes)
    # §12.7zzz20: the duplicate-echo gap's LEG half — the recorded
    # direction of the row behind each hash (the source half is the
    # query above). A duplicate skips the pairing pass below, so without
    # this echo the grids would show "Unpaired" for a row the ORIGINAL
    # commit paired.
    leg_echo = _existing_leg_echo(db, hashes)
    for draft in drafts:
        if draft.errors or draft.row_hash is None:
            continue
        # Slice 23 (the consolidation): the preview's matched account id
        # rides the draft — the flag gate's ``account`` cell reads it
        # (null = unbound). The preview's resolution runs once per import,
        # so every valid row sees the same bind state.
        draft.account_id = (
            preview_account.id if preview_account is not None else None
        )
        amount = parse_decimal(draft.amount, field="amount")
        draft.bucket = derive.bucket_for(
            preview_account,
            amount,
            category_buckets.get((draft.category or "").strip()),
        )
        # The duplicate-echo gap: a row already recorded carries the
        # ORIGINAL commit's source (the user's earlier binding wins over
        # the fresh derivation — the preview shows what the commit did).
        echoed = source_echo.get(draft.row_hash)
        if echoed is not None:
            draft.source_id = echoed
        else:
            draft.source_id = derive.source_for(
                draft.description, draft.category, amount, transfers, income_sources
            )
        # §12.7zzz20: the duplicate-echo gap's LEG half — a duplicate row
        # echoes the ORIGINAL commit's recorded direction. The duplicate
        # never pairs (the commit skips it — its counterpart already
        # carries the pair), so without this stamp the grid would show
        # "Unpaired" for a row the commit DID pair. Only a PAIRED
        # direction (outflow/inflow) is echoed — the neutral "transfer"
        # surplus stamp renders "Unpaired" anyway (``isPairedLeg``), so
        # the echo leaves it alone (the surplus row keeps its own
        # neutral derivation). The flag gate's ``paired`` reads the echo
        # below.
        echoed_leg = leg_echo.get(draft.row_hash)
        if echoed_leg in ("outflow", "inflow"):
            draft.leg = echoed_leg
    # The pairing runs over the valid rows only (a row with errors or a
    # missing amount never pairs).
    # §12.7zxh: a DUPLICATE occurrence never pairs — the commit skips the
    # row (its counterpart already carries the pair), so the preview must
    # not stamp a leg the commit would not write. The duplicate
    # definition mirrors ``_plan_import``: the first ``existing``
    # occurrences of a hash are the skipped ones; later in-file repeats
    # of the same hash stay pairable.
    pair_rows: List[_PreviewDraft] = []
    local_seen: Counter[str] = Counter()
    for draft in drafts:
        if draft.errors or draft.row_hash is None:
            continue
        if local_seen[draft.row_hash] < existing.get(draft.row_hash, 0):
            local_seen[draft.row_hash] += 1
            continue
        pair_rows.append(draft)
    pair_amounts = [
        parse_decimal(draft.amount, field="amount") for draft in pair_rows
    ]
    pair_plans = derive.plan_pairs(pair_rows, pair_amounts, transfers)
    # ``_PreviewDraft`` satisfies the derive.LegRow protocol through its
    # ``category``/``date``/``leg``/``leg_seeded`` fields; the stamp writes
    # the legs + the partner map back onto the drafts.
    partner_by_index = derive.stamp_pairs(pair_rows, pair_plans, transfers)
    for index, draft in enumerate(pair_rows):
        partner = partner_by_index.get(index)
        if partner is not None:
            draft.leg_partner_line = pair_rows[partner].line
    rows: List[ImportPreviewRow] = []
    for draft in drafts:
        if not draft.errors and draft.row_hash is not None:
            draft.duplicate = seen[draft.row_hash] < existing.get(draft.row_hash, 0)
            seen[draft.row_hash] += 1
        # §12.7zzz: the staged-row flag map — the classify stage's per-cell
        # fix prompts (the account/category/bucket/leg/source flags). The
        # pairing's partner lines are stamped above, so the leg flag's
        # pairing gate reads the FINAL state (an unpaired transfer row
        # flags; a paired leg does not).
        # §12.7zzz20: a DUPLICATE row echoes the original commit's leg
        # (the leg echo stamped it above) — it never pairs (the commit
        # skips it), yet when the echo carries a PAIRED direction
        # (outflow/inflow) its counterpart already carries the pair, so
        # the "Unpaired" leg flag must not fire. A surplus duplicate
        # whose recorded leg is the NEUTRAL "transfer" stamp stays
        # unpaired — the flag fires (the echo itself is the signal).
        paired = (
            draft.leg_partner_line is not None
            or (draft.duplicate and draft.leg in ("outflow", "inflow"))
        )
        # Slice 23 (the consolidation): the flag gate reads the preview
        # draft DIRECTLY — the ``FlaggedRow`` protocol view (the same
        # structural contract the plan row satisfies). The dedicated
        # staged-row shape died with the consolidation; one row shape per
        # stage, every derivation computed exactly once.
        flags = pipeline_classify.staged_flags(
            draft,
            transfer_names=transfers,
            paired=paired,
        )
        rows.append(
            ImportPreviewRow(
                line=draft.line,
                date=draft.date,
                description=draft.description,
                amount=draft.amount,
                category=draft.category,
                category_source=draft.category_source,
                bank_category=draft.bank_category,
                bucket=draft.bucket,
                leg=draft.leg,
                leg_partner_line=draft.leg_partner_line,
                source_id=draft.source_id,
                flags=flags,
                duplicate=draft.duplicate,
                errors=draft.errors,
            )
        )

    invalid_count = sum(1 for row in rows if row.errors)
    duplicate_count = sum(1 for row in rows if not row.errors and row.duplicate)
    ready_count = sum(1 for row in rows if not row.errors and not row.duplicate)
    fallback_count = 0
    new_category_count = 0
    proposed_names: set[str] = set()
    for row in rows:
        if row.errors or row.duplicate:
            continue
        if row.category_source == "fallback":
            fallback_count += 1
        elif row.category_source == "new":
            new_category_count += 1
            if row.category is not None:
                proposed_names.add(row.category)
    if invalid_count:
        warnings.append(
            f"{invalid_count} row(s) could not be parsed and will be skipped."
        )
    if duplicate_count:
        warnings.append(
            f"{duplicate_count} row(s) match transactions already recorded and "
            "will be skipped."
        )
    if new_category_count:
        shown_names = sorted(proposed_names)[:3]
        shown = ", ".join(shown_names)
        if len(proposed_names) > 3:
            shown += ", …"
        warnings.append(
            f"{new_category_count} row(s) use a new bank category ({shown}) — "
            "create the category or map it to an existing one before importing."
        )
    if fallback_count:
        warnings.append(
            f"{fallback_count} row(s) used a fallback category — review or add "
            "a merchant rule before importing."
        )
    if not payload.account.strip():
        warnings.append(
            "No account supplied — duplicate detection still works for future "
            "imports but cannot distinguish accounts."
        )
    return ImportPreviewResponse(
        columns=headers,
        mapping=ImportMapping(**mapping),
        rows=rows,
        warnings=warnings,
        total_rows=len(rows),
        valid_rows=ready_count,
        duplicate_rows=duplicate_count,
        invalid_rows=invalid_count,
        new_category_rows=new_category_count,
        account_match=_match_preview_account(db, payload.account),
    )


#: §12.7zzz: the type-style label vocabulary (``Credit Card`` / ``Debit``
#: / ``Mortgage`` …) lives in the pipeline's identity stage
#: (:data:`api.pipeline.identity.KIND_LABELS`) — the match chain's home.


def _match_preview_account(
    db: Session, account_label: str
) -> Optional[AccountResponse]:
    """The existing account the CSV's label matches (S1 CSV analogue).

    §12.7zzz: delegates to the pipeline's identity stage
    (:func:`api.pipeline.identity.match_account`) — the match chain (the
    numbered-label digits → the institution/label equality → the type-style
    kind label → the institution+empty-number find) has ONE home; this
    wrapper keeps the CSV call sites stable.
    """
    return pipeline_identity.match_account(db, account_label)


def _resolve_commit_account(db: Session, label: str) -> Optional[Account]:
    """Resolve-or-create the account an import label names (§12.7zxy).

    §12.7zzz: delegates to the pipeline's identity stage
    (:func:`api.pipeline.identity.resolve_account`) — the resolve-or-create
    chain (the existing match → ``spec_from_label`` reuse-or-create → the
    ``None`` escape hatch) has ONE home shared with the document path's
    auto-create.
    """
    return pipeline_identity.resolve_account(db, label)


def _transaction_bucket(
    account: Optional[Account],
    amount: Decimal,
    category_bucket: Optional[str],
) -> Optional[str]:
    """The import-time bucket tag for one committed transaction (§12.7zq).

    Delegates to :func:`api.services.derive.bucket_for` — the pure,
    shared derive stage (the document pipeline tags through the same
    function). Kept as a thin alias so the call sites and the seed's
    docstring reference stay stable.
    """
    return derive.bucket_for(account, amount, category_bucket)






@dataclass
class _PlannedRow:
    """One row the commit would insert — the pipeline's ONE row shape.

    The shared plan unit between :func:`commit_import` and
    :func:`process_import`: the same validation, dedupe, bucket derivation
    and transfer pairing run once, and both paths read the SAME result —
    the processed review grid shows exactly what the commit will do (the
    user's 2026-12-24 ask).

    **The stage contract (slice 23 — the consolidation).** This dataclass
    is the IN-MEMORY MIRROR of the master ``transactions`` table for the
    pipeline's stages: its column set mirrors ``api.models.Transaction``'s
    (date/description/amount/category/subcategory/source/notes on
    ``.row``, plus the stamped bindings — account, source, institution,
    bucket, leg, direction, import hash/batch). Each stage owns a slice
    of the row, and every derivation is computed EXACTLY ONCE:

    - **raw** (the extraction stages): the imported cells — date,
      description, amount, category, subcategory, notes, source label.
      The CSV parse (``process_csv``) or the document chain
      (``api.services.documents``) fills them; nothing here re-derives.
    - **resolved** (step 5, :mod:`api.pipeline.identity`): the account
      bind — ``account_id``/``account`` (the row-level re-link wins over
      the request-level bind) and the financial-institution stamp.
    - **derived** (steps 6–7, :mod:`api.pipeline.classify` +
      :mod:`api.services.derive`): ``bucket``, ``leg`` (+ ``leg_seeded``
      / ``leg_partner_line``), ``source_id`` — the same functions the
      commit stamps and the preview/process grids render.
    - **inserted** (step 8): ``commit_import`` copies the plan's values
      onto ``Transaction`` rows — no second derivation, no re-computation.

    The preview path (``preview_import``) reads the same derivations
    through its own draft (``_PreviewDraft``) + the shared
    :func:`api.pipeline.classify.staged_flags` gate (the ``FlaggedRow``
    protocol view) — one flag gate, one derivation chain, three
    consumers that can never disagree.
    """

    #: The originating commit row (the process path builds one per input).
    row: ImportCommitRow
    amount: Decimal
    row_hash: str
    #: The row-level account bind when the row carries its own
    #: ``account_id`` (the Edit Selected dialog's re-link), else the
    #: request-level bind — the same value the commit stamps.
    account_id: Optional[int]
    #: The resolved accounts row (display only; the process path fills it).
    account: Optional[Account]
    #: The row's category-suggestion source (the process path carries it on
    #: the input row; the commit path defaults it to "fallback").
    category_source: str
    bucket: Optional[str]
    #: ``"outflow"`` / ``"inflow"`` for a completed transfer pair leg,
    #: ``"transfer"`` for an unpaired transfer leg, null otherwise.
    leg: Optional[str]
    #: §12.7zr: whether ``leg`` came from the row's OWN explicit override
    #: (the Edit Selected dialog) rather than the plan's pairing stamp.
    #: The cross-group pairing pass (process_bank) must not treat a
    #: group-plan stamp ("outflow"/"inflow"/"transfer") as a user choice.
    leg_seeded: bool
    #: The partner row's line in this pair; null for unpaired rows.
    leg_partner_line: Optional[int]
    #: §12.7zu: the income source the commit binds the row to — the row's
    #: OWN ``source_id`` when set (the user's review pick), else the
    #: derive stage's family-label match against the existing sources,
    #: null = Unassigned.
    source_id: Optional[int]
    #: §12.7zvv: the financial-institution entity id the commit stamps on
    #: the row — the bound account's institution, else the import's
    #: account-label institution (resolved/created once per commit), null
    #: when the commit carries no account identity at all.
    financial_institution_id: Optional[int]

    # --- the derive.LegRow protocol view ---------------------------------
    # ``derive.stamp_pairs`` reads ``category``/``date``/``leg``/
    # ``leg_seeded`` off the row directly; these properties expose the
    # plan row's own fields (the category + date live on ``.row``) so the
    # SAME shared algorithm runs on the plan rows.

    @property
    def category(self) -> Optional[str]:
        """The row's category name (the pairing reads this)."""
        return self.row.category

    @property
    def date(self) -> date:
        """The row's date (the pairing's grouping key)."""
        return self.row.date


@dataclass
class _ImportPlan:
    """The full dry-run plan for one commit (or the process endpoint)."""

    #: Rows in payload order (every input row), duplicates included.
    planned: List[_PlannedRow]
    #: The dedupe-skipped lines (already recorded).
    skipped_lines: List[int]
    #: The completed transfer pairs (indexes into ``insertable``).
    pair_plans: List[derive.PairPlan]
    #: The insertable rows (subset of ``planned`` rows, payload order).
    insertable: List[_PlannedRow]
    #: Per-row validation errors (a row with errors never inserts; the
    #: commit would 400 on it).
    errors_by_line: Dict[int, List[str]]


def _plan_import(
    db: Session,
    payload: ImportCommitRequest,
    *,
    account_override: Optional[Account] = None,
    auto_create: bool = False,
) -> _ImportPlan:
    """Run the commit's whole derivation chain WITHOUT inserting (§12.7zp).

    Every check ``commit_import`` applies — the sign-class validation, the
    multiset dedupe, the bucket derivation and the transfer pairing — runs
    here once; ``commit_import`` consumes the plan to insert and
    ``process_import`` returns it as the processed review rows. The account
    the derivations see is ``account_override`` when given (the process
    path resolves each row's own re-linked account) else the payload's
    request-level ``account_id``; rows carrying their own ``account_id``
    override the request bind individually.

    §12.7zxy ``auto_create``: the COMMIT's mandatory binding — when the
    payload carries no ``account_id``, the request-level account resolves
    through :func:`_resolve_commit_account` (reuse-or-create over the
    import label) instead of staying unbound. The dry-run ``process_import``
    keeps ``False`` (its preview must not mutate the account list).
    """
    categories = _category_map(db)
    transfer_names = _transfer_categories(db)
    sign_agnostic_names = _sign_agnostic_names(db)
    category_buckets = _category_bucket_map(db)
    source_ids = {row.source_id for row in payload.rows if row.source_id is not None}
    for source_id in sorted(source_ids):
        if db.get(IncomeSource, source_id) is None:
            raise ValueError(f"Unknown income source '{source_id}'")
    # §12.7zo: the tag inputs loaded once per commit — the bound account
    # (None when unbound) and the name → bucket table for the fallback.
    bound_account: Optional[Account] = account_override
    if bound_account is None and payload.account_id is not None:
        bound_account = db.get(Account, payload.account_id)
        if bound_account is None:
            raise ValueError(f"Unknown account '{payload.account_id}'")
    if bound_account is None and auto_create and payload.account.strip():
        # §12.7zxy: the commit's mandatory label binding — reuse-or-create
        # the account the import label names (the escape hatch: an
        # unparsable label leaves the rows unbound, never fails the commit).
        bound_account = _resolve_commit_account(db, payload.account)
    # §12.7zzz23 (the dedupe fix): the account identity key the row hashes
    # key on — the BOUND account's stable identity when the commit bound
    # one (the mandatory path resolves the label to an account first), else
    # the label's own stable identity (``acct:<id>`` when it names an
    # existing account, else the collapsed label). A label TEXT flip that
    # resolves to the same account hashes identically → the re-import
    # dedupes; an unresolvable label keys itself (the escape hatch).
    if bound_account is not None:
        account_key = f"acct:{bound_account.id}"
    else:
        account_key = pipeline_identity.account_identity_key(db, payload.account)
    # §12.7zvv: the financial-institution entity the commit stamps on every
    # row — the bound account's institution, else the import's account-label
    # institution (resolved/created ONCE per commit through the alias
    # families, so "NFCU" and "Navy Federal Credit Union" stamp ONE
    # entity); null when the commit carries no account identity at all.
    fallback_institution: Optional[int] = None
    if payload.account.strip():
        try:
            fallback_institution = accounts_service.resolve_institution(
                db, payload.account
            ).id
        except ValueError:
            fallback_institution = None
    errors_by_line: Dict[int, List[str]] = {}
    validated: List[Tuple[ImportCommitRow, Decimal, str]] = []
    for row in payload.rows:
        errors: List[str] = []
        if row.category not in categories:
            errors.append(f"Line {row.line}: unknown category '{row.category}'")
        amount = money(parse_decimal(row.amount, field="amount"), field="amount")
        if amount == ZERO:
            errors.append(f"Line {row.line}: amount must not be zero")
        if (
            row.category in categories
            and row.category not in transfer_names
            and row.category not in sign_agnostic_names
        ):
            is_income = categories[row.category]
            if is_income and amount < ZERO:
                errors.append(
                    f"Line {row.line}: income categories require a positive amount"
                )
            if not is_income and amount > ZERO:
                errors.append(
                    f"Line {row.line}: payment categories require a negative amount"
                )
        row_hash = import_hash(account_key, row.date, amount, row.description)
        validated.append((row, amount, row_hash))
        errors_by_line[row.line] = errors
    # The plan's own rows only carry the per-row re-link account; the
    # request-level bind applies to rows without one.
    row_accounts: Dict[int, Account] = {}
    account_ids = {
        row.account_id for row in payload.rows if row.account_id is not None
    }
    for account_id in sorted(account_ids):
        account_row = db.get(Account, account_id)
        if account_row is None:
            raise ValueError(f"Unknown account '{account_id}'")
        row_accounts[account_id] = account_row
    existing = _existing_hash_counts(db, [h for _, _, h in validated])
    # §12.7zu: the source derivation inputs loaded once per plan — the
    # family-label match runs against the existing sources (the same
    # normalization the suggestions panel uses).
    income_sources = list(db.scalars(select(IncomeSource)).all())
    # §12.7zzz20: the duplicate-echo gap's LEG half — the recorded
    # direction behind each hash (the source echo is ``derive.source_for``
    # per row below). A skipped duplicate never pairs, so without this
    # echo the processed grid would show "Unpaired" for a row the
    # ORIGINAL commit paired.
    leg_echo = _existing_leg_echo(db, [h for _, _, h in validated])
    # §12.7zzz20: the multiset's skipped lines, precomputed — a hash's
    # FIRST ``existing`` occurrences are the duplicates (the commit skips
    # them; a later in-file repeat of the same hash stays pairable). The
    # per-row duplicate flag AND the leg echo below both read this set, so
    # the two can never disagree.
    seen: Counter[str] = Counter()
    skipped_set: set[int] = set()
    for row, _amount, row_hash in validated:
        if seen[row_hash] < existing.get(row_hash, 0):
            seen[row_hash] += 1
            skipped_set.add(row.line)
    seen = Counter()
    skipped_lines: List[int] = []
    planned: List[_PlannedRow] = []
    insertable: List[_PlannedRow] = []
    for row, amount, row_hash in validated:
        # §12.7zzz20: the duplicate-echo gap's LEG half — a skipped
        # duplicate never reaches the pair pass, so it carries the
        # ORIGINAL commit's recorded direction as its echo (the processed
        # grid shows "Paired" for a row the commit paired). Only a PAIRED
        # direction (outflow/inflow) is echoed — the neutral "transfer"
        # surplus stamp renders "Unpaired" anyway.
        echoed_leg = leg_echo.get(row_hash)
        if row.line not in skipped_set or echoed_leg not in ("outflow", "inflow"):
            echoed_leg = None
        # §12.7zp: the row-level re-link wins over the request-level bind.
        # §12.7zxy: the auto-created label account IS the request-level
        # fallback for rows without their own ``account_id``.
        fallback_account_id = (
            payload.account_id
            if payload.account_id is not None
            else bound_account.id
            if bound_account is not None
            else None
        )
        row_account_id = (
            row.account_id if row.account_id is not None else fallback_account_id
        )
        row_account = (
            row_accounts.get(row.account_id)
            if row.account_id is not None
            else bound_account
        )
        planned_row = _PlannedRow(
            row=row,
            amount=amount,
            row_hash=row_hash,
            account_id=row_account_id,
            account=row_account,
            # The process path carries the source on the input row; the
            # commit path's rows never had one (the plan defaults it).
            category_source=getattr(row, "category_source", "fallback"),
            bucket=(
                # §12.7zzz16: the row's OWN bucket override (the dialogs'
                # Bucket select) wins the derive stage's sign/kind
                # derivation — the plan pre-computes it and the commit
                # stamps the same value.
                row.bucket
                if row.bucket is not None
                else _transaction_bucket(
                    row_account,
                    amount,
                    category_buckets.get(row.category.strip()),
                )
            ),
            # §12.7zr: the row-level leg override (the Edit Selected
            # dialog) seeds the row's leg BEFORE the pairing stamp — the
            # explicit leg wins; an unset one stays null and the pair
            # pass below stamps it. ``leg_seeded`` records that the value
            # is the USER's (not a later pairing stamp), so the
            # cross-group pairing pass can tell the two apart.
            # §12.7zzz20: an unset leg on a SKIPPED duplicate falls back
            # to the ORIGINAL commit's recorded direction (``echoed_leg``
            # above) — the processed grid shows "Paired" for a row the
            # commit paired. The echo is a record, not the user's choice:
            # ``leg_seeded`` stays False, so a later in-file pair of the
            # same key can still re-derive it.
            leg=row.leg if row.leg is not None else echoed_leg,
            leg_seeded=row.leg is not None,
            leg_partner_line=None,
            # §12.7zu: the user's review pick wins; otherwise the derive
            # stage's family-label match against the existing sources.
            source_id=(
                row.source_id
                if row.source_id is not None
                else derive.source_for(
                    row.description, row.category, amount, transfer_names, income_sources
                )
            ),
            # §12.7zvv: the row's institution stamp — the bound account's
            # institution wins; else the import-label fallback; else null
            # (manual/unidentified rows stay unstamped until bound).
            financial_institution_id=(
                row_account.financial_institution_id
                if row_account is not None
                else fallback_institution
            ),
        )
        planned.append(planned_row)
        if seen[row_hash] < existing.get(row_hash, 0):
            seen[row_hash] += 1
            skipped_lines.append(row.line)
            continue
        seen[row_hash] += 1
        insertable.append(planned_row)
    pair_plans = derive.plan_pairs(
        insertable,
        [item.amount for item in insertable],
        transfer_names,
    )
    # Stamp the pair legs (both directions + each leg's partner line) onto
    # the insertable rows, then the surplus unpaired legs — the §12.7zr
    # algorithm, now ONE shared implementation (``derive.stamp_pairs``):
    # an explicit ``leg`` (the user's, ``leg_seeded``) keeps its direction
    # and the UNSEEDED partner receives the pair's complement (the
    # explicit choice decides which side of the pair is outflow vs
    # inflow — the pair still forms; the Transfer row still links); both
    # legs unseeded → the derived stamp (the negative leg is the
    # outflow); both seeded → each keeps its own.
    partner_by_index = derive.stamp_pairs(insertable, pair_plans, transfer_names)
    for index, item in enumerate(insertable):
        partner = partner_by_index.get(index)
        if partner is not None:
            item.leg_partner_line = insertable[partner].row.line
    return _ImportPlan(
        planned=planned,
        skipped_lines=skipped_lines,
        pair_plans=pair_plans,
        insertable=insertable,
        errors_by_line=errors_by_line,
    )


def process_import(
    db: Session, payload: ImportProcessRequest
) -> ImportProcessResponse:
    """§12.7zp: the processing dry run — what the commit would do, per row.

    The review UI's "Send to Processing" step: the same validation, dedupe,
    bucket derivation and transfer pairing as the commit, returned as
    planned rows (category, bucket, account, leg) WITHOUT inserting
    anything. The plan half is deterministic — exactly what the commit
    will stamp, so the processed grid is the final shape the user reviews
    before committing. §12.7zv folds in the Enrich half: when ``enrich``
    is set (the default), the response ALSO carries the validated
    category-gate suggestions for the plan's unruled rows — the same
    gate the rules-suggest endpoint runs. The commit path never enriches.
    """
    plan = _plan_import(
        db,
        ImportCommitRequest(
            account=payload.account,
            account_id=payload.account_id,
            rows=[
                ImportCommitRow(
                    line=row.line,
                    date=row.date,
                    description=row.description,
                    amount=row.amount,
                    category=row.category,
                    source_id=row.source_id,
                    account_id=row.account_id,
                    # §12.7zr: the row-level leg override rides the plan
                    # so the process response echoes the explicit leg.
                    leg=row.leg,
                    # §12.7zzz16: the row-level bucket override rides the
                    # plan so the process response echoes the explicit
                    # bucket (the commit stamps the same value).
                    bucket=row.bucket,
                )
                for row in payload.rows
            ],
        ),
    )
    # The plan's rows never carry the input's ``category_source`` (the
    # commit rows have none); map it back by line so the processed grid
    # shows where each category came from.
    category_source_by_line = {
        row.line: row.category_source for row in payload.rows
    }
    accounts_by_id = {
        account.id: account
        for account in db.scalars(select(Account)).all()
    }
    # §12.7zu: the source names for the derived source display (the
    # ProcessedRow carries ``source_name`` so the processed grid can show
    # the derived source without a second round-trip).
    source_names_by_id = {
        source.id: source.name
        for source in db.scalars(select(IncomeSource)).all()
    }
    warnings: List[str] = []
    rows: List[ProcessedRow] = []
    duplicates = 0
    importable = 0
    for item in plan.planned:
        errors = plan.errors_by_line.get(item.row.line, [])
        duplicate = item.row.line in plan.skipped_lines
        if not errors and not duplicate:
            importable += 1
        if duplicate:
            duplicates += 1
        account_row = (
            accounts_by_id.get(item.account_id) if item.account_id is not None else None
        )
        rows.append(
            ProcessedRow(
                line=item.row.line,
                date=item.row.date.isoformat(),
                description=item.row.description,
                amount=format(item.amount, "f"),
                category=item.row.category,
                category_source=category_source_by_line.get(
                    item.row.line, item.category_source
                ),
                bucket=item.bucket,
                account_id=item.account_id,
                account=(
                    AccountResponse.model_validate(account_row)
                    if account_row is not None
                    else None
                ),
                source_id=item.source_id,
                source_name=(
                    source_names_by_id.get(item.source_id)
                    if item.source_id is not None
                    else None
                ),
                leg=item.leg,  # type: ignore[arg-type]
                leg_seeded=item.leg_seeded,
                leg_partner_line=item.leg_partner_line,
                duplicate=duplicate,
                errors=errors,
            )
        )
        if errors:
            warnings.append(errors[0])
    if not payload.account.strip():
        warnings.append(
            "No account supplied — duplicate detection still works for future "
            "imports but cannot distinguish accounts."
        )
    # §12.7zv: the Enrich half — the same validated gate the rules-suggest
    # endpoint runs, on the process input's rows. The family core's
    # ``bank_category`` rides the row's category ONLY when the input's own
    # ``category_source`` says the category came from the bank's label
    # (``bank``/``mapped``) — that re-claims the row at the chain's bank
    # step, exactly like a CSV's Category column. A ``rule``/``fallback``/
    # ``new`` row's category is the app's own resolved choice (the sign
    # fallback or an undecided new-label proposal), so those rows pass an
    # empty label and the chain's rule/transfer steps decide whether they
    # stay unruled — the gate proposes only for the genuinely unruled.
    suggestions: List[AiCategorySuggestion] = []
    suggest_error = ""
    if payload.enrich:
        enriched = _propose_for_rows(
            db,
            [
                (
                    row.date,
                    row.description,
                    row.amount,
                    row.category
                    if row.category_source in ("bank", "mapped")
                    else "",
                )
                for row in payload.rows
            ],
        )
        suggestions = enriched.suggestions
        suggest_error = enriched.error
    return ImportProcessResponse(
        rows=rows,
        importable=importable,
        duplicates=duplicates,
        transfers_created=len(plan.pair_plans),
        warnings=warnings,
        suggestions=suggestions,
        suggest_error=suggest_error,
    )


def commit_import(
    db: Session, payload: ImportCommitRequest, *, commit: bool = True
) -> ImportCommitResult:
    """Insert approved CSV rows in one transaction, skipping duplicates.

    Commits the inserted rows and the import batch by default; when
    ``commit=False`` the rows are only flushed and the caller owns the
    commit (used by the document commit path so the audit row lands in the
    same transaction as the imported rows).

    S2 (D2/D10): rows whose category is a transfer category (``is_transfer``)
    accept EITHER sign. Two transfer rows in one commit with the same date,
    opposite signs and equal amounts become ONE
    :class:`~api.models.Transfer` row: each leg carries the pair's
    ``transfer_pair_id`` plus its ``direction`` (``inflow`` for the positive
    leg, ``outflow`` for the negative one). A transfer row with no
    opposite-sign partner stays unpaired (``direction="transfer"``, no
    Transfer row yet — the Banking-settings backfill pairs it later).
    """
    source = payload.source.strip() or IMPORT_SOURCE
    # §12.7zp: the whole derivation chain (sign validation, multiset dedupe,
    # bucket tag, transfer pairing) lives in the shared plan the process
    # endpoint returns too — the commit inserts the plan's rows as-is, so
    # the processed review grid shows exactly what this commit does.
    # §12.7zxy: the commit binds MANDATORILY — a payload without an
    # ``account_id`` resolves-or-creates the account its label names
    # (the dry-run process path keeps the escape hatch).
    plan = _plan_import(db, payload, auto_create=True)
    # Fail on the FIRST validation error (the pre-plan behavior: the commit
    # 400s the whole payload, not just the bad row).
    for line in sorted(plan.errors_by_line):
        errors = plan.errors_by_line[line]
        if errors:
            raise ValueError(errors[0])
    skipped_lines = list(plan.skipped_lines)
    created: List[Transaction] = []
    note_text = (
        f"Imported from {payload.filename}" if payload.filename else "Imported from CSV"
    )
    # One batch groups every row this commit inserts so the history card can
    # list and revert the import as a unit. A fully-duplicate commit inserts
    # nothing and creates no batch.
    batch: Optional[ImportBatch] = None
    if plan.insertable:
        batch = ImportBatch(
            source_kind="statement"
            if source == STATEMENT_IMPORT_SOURCE
            else "csv",
            filename=payload.filename,
            account=payload.account,
            source_label=source,
            transaction_count=len(plan.insertable),
        )
        db.add(batch)
        db.flush()
    pair_plans = plan.pair_plans
    for item in plan.insertable:
        transaction = Transaction(
            date=datetime.combine(item.row.date, time.min),
            description=item.row.description.strip(),
            amount=item.amount,
            category=item.row.category.strip(),
            subcategory=item.row.subcategory.strip(),
            is_child_support=(item.row.category.strip() == "Child Support"),
            source=source,
            notes=item.row.notes.strip() or note_text,
            import_hash=item.row_hash,
            import_batch_id=batch.id if batch is not None else None,
            # §12.7zp: the row-level re-link (Edit Selected dialog) wins
            # over the request-level bind.
            account_id=item.account_id,
            # §12.7zu: the plan's derived source — the user's review pick
            # when set, else the family-label match against the existing
            # sources (the preview + process show the same derivation).
            source_id=item.source_id,
            # §12.7zvv: the plan's institution stamp — the bound account's
            # institution, else the import-label fallback (the bank groups
            # resolve through the same bridge); null for manual rows.
            financial_institution_id=item.financial_institution_id,
            # §12.7zo: the import-time bucket tag (account kind → the
            # statement's generic label → the category's bucket) — the
            # plan pre-computed it (the process endpoint shows the same).
            bucket=item.bucket,
            direction=None,
        )
        db.add(transaction)
        created.append(transaction)
    for index, item in enumerate(plan.insertable):
        # The plan already ran the §12.7zr stamp algorithm
        # (``derive.stamp_pairs``): the seeded row keeps the user's leg,
        # the unseeded partner received the pair's complement, the
        # surplus unpaired legs took the neutral ``transfer`` stamp. The
        # commit just copies the plan's legs onto the transactions —
        # one algorithm, no second hand-synced copy here.
        created[index].direction = item.leg  # type: ignore[assignment]
    try:
        db.flush()
        pair_ids = derive.link_pairs(
            db, created, pair_plans, _transfer_categories(db)
        )
        transaction_ids = [transaction.id for transaction in created]
        if commit:
            db.commit()
    except Exception:
        db.rollback()
        raise
    return ImportCommitResult(
        imported=len(created),
        skipped_duplicates=len(skipped_lines),
        transaction_ids=transaction_ids,
        skipped_lines=skipped_lines,
        batch_id=batch.id if batch is not None else None,
        transfers_created=len(pair_ids),
    )


def list_import_batches(db: Session) -> List[ImportBatch]:
    """Import history, newest first (``created_at desc, id desc``)."""
    return list(
        db.scalars(
            select(ImportBatch).order_by(
                ImportBatch.created_at.desc(), ImportBatch.id.desc()
            )
        )
    )


def purge_reverted_batches(db: Session) -> int:
    """Delete every reverted batch row from the import history.

    A reverted batch's transactions are already gone (the revert deleted
    them) and its row only lingers as a "Reverted" ghost in the history.
    Purging removes those ghosts; active batches (and their rows) are
    untouched. Returns the number of batch rows removed.
    """
    stale = list(
        db.scalars(select(ImportBatch).where(ImportBatch.reverted_at.is_not(None)))
    )
    for batch in stale:
        db.delete(batch)
    db.commit()
    return len(stale)


def unbound_counts_by_batch(db: Session) -> Dict[int, int]:
    """Unbound-transaction counts per import batch (fail-safe on bad rows).

    The Banking-settings bind-batch card offers a bulk bind for exactly
    these rows. A batch whose rows are all bound (or reverted) is absent
    from the map; callers default to 0.
    """
    try:
        rows = db.execute(
            select(Transaction.import_batch_id, func.count())
            .where(
                Transaction.import_batch_id.is_not(None),
                Transaction.account_id.is_(None),
            )
            .group_by(Transaction.import_batch_id)
        ).all()
        return {
            int(batch_id): int(count)
            for batch_id, count in rows
            if batch_id is not None
        }
    except Exception:
        return {}


def _legless_transfer_ids(
    db: Session, exclude_batch_id: Optional[int] = None
) -> List[int]:
    """Transfer ids whose transaction legs are all gone (§12.7zk).

    An import-commit Transfer exists only while its two legs exist. When
    a leg dies — this revert (``exclude_batch_id``'s rows are counted as
    gone, even though they are still on the session) or any earlier one —
    its Transfer row is an orphan: no legs, no account sides, invisible
    to the Banking-settings backfill (which pairs from live legs). Left
    behind they inflate the ledger and the transfer total with ghosts
    (the prod "230 transfers" residue). A pair whose legs still live in
    ANOTHER batch survives.
    """
    pair_ids = list(db.scalars(select(Transfer.id)).all())
    if not pair_ids:
        return []
    legs = db.execute(
        select(Transaction.transfer_pair_id, Transaction.import_batch_id).where(
            Transaction.transfer_pair_id.in_(pair_ids)
        )
    ).all()
    remaining: Dict[int, int] = defaultdict(int)
    for pair_id, batch_id in legs:
        if exclude_batch_id is not None and batch_id == exclude_batch_id:
            continue
        remaining[pair_id] += 1
    return [pair_id for pair_id in pair_ids if remaining.get(pair_id, 0) == 0]


def revert_import_batch(db: Session, batch_id: int) -> int:
    """Delete one batch's transactions and stamp ``reverted_at``.

    Returns the number of transactions deleted. Only tracker transactions
    are touched (never ledger rows). Raises ``ValueError`` when the batch is
    missing or was already reverted.

    S2: every transfer whose legs are all gone after this revert dies too —
    the pair only exists because of this import (a leg pair from an older
    batch survives). That includes the CROSS-BATCH shape: a combined
    statement's legs live in separate per-account batches, so the first
    revert clears one leg's pair id and the second finds only 1 leg — the
    old same-batch test kept the Transfer row as an orphan (§12.7zk).
    Pre-existing legless ghosts (from earlier partial reverts) are swept
    here too. The legs' ``transfer_pair_id`` is cleared before the
    transactions are deleted so the FK stays satisfiable.
    """
    batch = db.get(ImportBatch, batch_id)
    if batch is None:
        raise ValueError("Import batch not found")
    if batch.reverted_at is not None:
        raise ValueError("Import batch was already reverted")
    deleted = db.execute(
        select(Transaction).where(Transaction.import_batch_id == batch_id)
    ).scalars().all()
    for transaction in deleted:
        if transaction.transfer_pair_id is not None:
            transaction.transfer_pair_id = None
            db.flush()
    # Every Transfer whose legs are now all gone dies with this revert:
    # this batch's own pairs, any cross-batch pair this batch just
    # orphaned, and any pre-existing ghost an earlier partial revert
    # left behind. Transfers whose legs still live in another batch
    # survive. ``exclude_batch_id`` counts this batch's rows as gone
    # even though they are still on the session (the deletes below).
    for pair_id in _legless_transfer_ids(db, exclude_batch_id=batch_id):
        transfer = db.get(Transfer, pair_id)
        if transfer is not None:
            db.delete(transfer)
    count = 0
    for transaction in deleted:
        # S4 (§5.1/R1): allocation rows die with their transaction.
        _delete_allocations(db, transaction.id)
        db.delete(transaction)
        count += 1
    batch.reverted_at = datetime.now(UTC)
    db.commit()
    return count


def purge_orphan_transfers(db: Session) -> int:
    """Delete every Transfer row whose legs are all gone (§12.7zk).

    The reset-script / ledger-hygiene sweep: a legless Transfer is a
    ghost — its pair died with its legs, it has no account sides to bind
    and the Banking-settings backfill can never complete it (it pairs
    from live legs). Returns the number of Transfer rows removed.
    """
    orphan_ids = _legless_transfer_ids(db, exclude_batch_id=None)
    for pair_id in orphan_ids:
        transfer = db.get(Transfer, pair_id)
        if transfer is not None:
            db.delete(transfer)
    db.commit()
    return len(orphan_ids)




# ---------------------------------------------------------------------------
# §12.7y-next: the AI-proposes-a-category-and-rule approval flow
# ---------------------------------------------------------------------------



# ---------------------------------------------------------------------------
# §12.7zzz19: the rule family's re-export surface — the router + the
# documents bridge keep ``process_csv_service.<name>`` working unchanged;
# the implementations live in ``api.services.csv_rules``.
# ---------------------------------------------------------------------------
from api.services.csv_rules.gate import (  # noqa: E402
    _ACCEPT_CATCHALLS,
    _MAX_SUGGESTION_EXAMPLES,
    _collapse_label,
    _create_category_for_accept,
    _propose_for_families,
    _propose_for_rows,
    _statement_suggestion_rows,
    _summarize_gate_context,
    _unruled_families,
    _unruled_families_for_rows,
    _validate_ai_suggestions,
    accept_category_suggestion,
    propose_category_suggestion,
)
from api.services.csv_rules.rules import (  # noqa: E402
    ALIASES_KEY,
    REFUND_CATEGORY_NAME,
    TRANSFER_PATTERNS,
    WITHDRAWAL_PATTERNS,
    RuleConflictError,
    _category_map,
    _matches_transfer_pattern,
    _matches_withdrawal_pattern,
    _normalize_pattern,
    _read_alias_map,
    _refund_category,
    _resolve_transfer_category,
    _rule_pattern_taken,
    _sign_agnostic_names,
    _suggest_category,
    _transfer_categories,
    _validate_rule_category,
    create_rule,
    delete_category_alias,
    delete_rule,
    get_category_aliases,
    list_category_aliases,
    list_rules,
    rerun_rule_engine,
    resolve_bank_category,
    set_category_alias,
    update_rule,
)

#: §12.7zzz19: the re-export surface (the ``__all__`` entries silence the
#: F401s the same way :mod:`api.services.process_doc` does after ITS split;
#: the order is ruff's RUF022 isort order — ASCII, ``_``-prefixed first).
__all__ = [
    "ALIASES_KEY",
    "REFUND_CATEGORY_NAME",
    "TRANSFER_PATTERNS",
    "WITHDRAWAL_PATTERNS",
    "_ACCEPT_CATCHALLS",
    "_MAX_SUGGESTION_EXAMPLES",
    "RuleConflictError",
    "_category_map",
    "_collapse_label",
    "_create_category_for_accept",
    "_matches_transfer_pattern",
    "_matches_withdrawal_pattern",
    "_normalize_pattern",
    "_propose_for_families",
    "_propose_for_rows",
    "_read_alias_map",
    "_refund_category",
    "_resolve_transfer_category",
    "_rule_pattern_taken",
    "_sign_agnostic_names",
    "_statement_suggestion_rows",
    "_suggest_category",
    "_summarize_gate_context",
    "_transfer_categories",
    "_unruled_families",
    "_unruled_families_for_rows",
    "_validate_ai_suggestions",
    "_validate_rule_category",
    "accept_category_suggestion",
    "create_rule",
    "delete_category_alias",
    "delete_rule",
    "get_category_aliases",
    "list_category_aliases",
    "list_rules",
    "propose_category_suggestion",
    "rerun_rule_engine",
    "resolve_bank_category",
    "set_category_alias",
    "update_rule",
]
