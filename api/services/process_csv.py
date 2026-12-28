"""CSV bank statement preview, dedupe and commit plus merchant rules.

Every amount is parsed into :class:`decimal.Decimal` (ROUND_HALF_UP cents);
floats never enter the math. Parsing is deterministic and AI-free; the same
preview/commit/dedupe plumbing is intended to be reused by document imports.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, UTC
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Dict, List, Literal, Mapping, Optional, Sequence, Tuple

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from api.database import money, parse_decimal
from api.models import (
    Account,
    FinancialCategory,
    ImportBatch,
    IncomeSource,
    KVState,
    MerchantRule,
    Transaction,
    Transfer,
)
from api.schemas import (
    MAX_IMPORT_ROWS,
    AccountCreate,
    AccountResponse,
    AiCategorySuggestion,
    AiCategorySuggestionRequest,
    AiCategorySuggestionResponse,
    CategoryCreate,
    CategorySuggestionAcceptRequest,
    CategorySuggestionAcceptResult,
    ImportCommitRequest,
    ImportCommitResult,
    ImportCommitRow,
    ImportMapping,
    ImportPreviewRequest,
    ImportPreviewResponse,
    ImportPreviewRow,
    ImportProcessRequest,
    ImportProcessResponse,
    MerchantRuleCreate,
    MerchantRuleResponse,
    MerchantRuleUpdate,
    ProcessedRow,
    RerunRuleEngineResult,
)
from api.services import derive
from api.services import accounts as accounts_service
from api.services import category_policy as policy_module
from api.services.incomes import delete_allocations_for_transaction as _delete_allocations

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
_NON_ALNUM = re.compile(r"[^a-z0-9]+")

#: Stopwords dropped during category-label normalization so "Payments and
#: Credits" and "Payment/Credit" normalize identically.
CATEGORY_STOPWORDS = frozenset({"and", "the", "of", "a", "an"})

#: KVState key holding the bank-category alias map: a JSON object mapping
#: alias keys (``category_alias_key`` slugs) to
#: ``{"bank_category": ..., "category": ...}`` records. No migration — the
#: same table the section settings persist through.
ALIASES_KEY = "bank_category_aliases"

#: ``FinancialCategory.name`` is capped at 80 characters; proposed new
#: category names are truncated to this limit.
CATEGORY_NAME_MAX_LENGTH = 80


class RuleConflictError(ValueError):
    """Raised when a merchant rule pattern already exists (case-insensitive)."""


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


def normalize_category_label(value: str) -> str:
    """Normalize a bank/app category label into a comparison token string.

    Lowercase → every non-alphanumeric run becomes one space → drop the
    stopwords ``{and, the, of, a, an}`` → collapse/strip spaces. Pure and
    deterministic: ``"Food & Dining"`` and ``"food dining"`` both normalize
    to ``"food dining"``.
    """
    lowered = value.lower()
    tokens = [token for token in _NON_ALNUM.sub(" ", lowered).split() if token]
    kept = [token for token in tokens if token not in CATEGORY_STOPWORDS]
    return " ".join(kept)


def squash_label(value: str) -> str:
    """Join the normalized tokens of a label with no spaces.

    Lets squashed equality catch ``"Health Care" == "Healthcare"``.
    """
    return "".join(normalize_category_label(value).split())


def category_alias_key(value: str) -> str:
    """Deterministic alias slug: normalized tokens joined with ``"-"``.

    ``"Payment/Credit"`` becomes ``"payment-credit"``. The same label always
    produces the same key, so the alias store upserts by this slug.
    """
    return "-".join(normalize_category_label(value).split())


def _read_alias_map(db: Session) -> Dict[str, Dict[str, str]]:
    """Raw alias map from KVState; any storage problem degrades to ``{}``."""
    row = db.get(KVState, ALIASES_KEY)
    if row is None or not row.value:
        return {}
    try:
        raw = json.loads(row.value)
    except ValueError:
        return {}
    if not isinstance(raw, dict):
        return {}
    return raw


def list_category_aliases(db: Session) -> List[Dict[str, str]]:
    """Persisted bank-category aliases, sorted by bank category.

    Entries whose target category no longer exists, or malformed rows
    (missing/blank fields, non-string values), are dropped fail-safe.
    """
    try:
        raw_map = _read_alias_map(db)
    except Exception:
        return []
    categories = _category_map(db)
    entries: List[Dict[str, str]] = []
    for key, record in raw_map.items():
        if not isinstance(key, str) or not isinstance(record, dict):
            continue
        bank_category = record.get("bank_category")
        category = record.get("category")
        if not isinstance(bank_category, str) or not isinstance(category, str):
            continue
        bank_category = bank_category.strip()
        category = category.strip()
        if not bank_category or not category:
            continue
        if category not in categories:
            continue
        entries.append({"key": key, "bank_category": bank_category, "category": category})
    entries.sort(key=lambda entry: (entry["bank_category"], entry["key"]))
    return entries


def get_category_aliases(db: Session) -> Dict[str, str]:
    """Alias key → app category name (the resolution step-1 lookup table)."""
    return {entry["key"]: entry["category"] for entry in list_category_aliases(db)}


def set_category_alias(db: Session, bank_category: str, category: str) -> List[Dict[str, str]]:
    """Upsert one alias (by alias key) and return the full alias list.

    ``ValueError`` when either side is blank or the target category does not
    exist. Writes the KVState JSON blob (creating it when missing).
    """
    bank = bank_category.strip()
    target = category.strip()
    if not bank:
        raise ValueError("Bank category must not be blank")
    if not target:
        raise ValueError("Category must not be blank")
    if _category_map(db).get(target) is None:
        raise ValueError(f"Unknown category: {target}")
    key = category_alias_key(bank)
    raw_map = _read_alias_map(db)
    raw_map[key] = {"bank_category": bank, "category": target}
    row = db.get(KVState, ALIASES_KEY)
    serialized = json.dumps(raw_map, sort_keys=True)
    if row is None:
        db.add(KVState(key=ALIASES_KEY, value=serialized))
    else:
        row.value = serialized
    db.commit()
    return list_category_aliases(db)


def delete_category_alias(db: Session, key: str) -> bool:
    """Remove one alias by key; ``False`` when it is missing."""
    raw_map = _read_alias_map(db)
    if key not in raw_map:
        return False
    del raw_map[key]
    row = db.get(KVState, ALIASES_KEY)
    if row is None:
        return False
    row.value = json.dumps(raw_map, sort_keys=True)
    db.commit()
    return True


def _category_map(db: Session) -> Dict[str, bool]:
    """Category name → ``is_income`` flag (the sign-compatibility table).

    Transfer categories (``is_transfer``) carry ``False`` here like the
    payment categories; the transfer-aware callers (:func:`_suggest_category`,
    :func:`commit_import`) consult :func:`_transfer_categories` to accept
    their sign-agnostic rows.

    §12.7zxp: now a thin projection of the policy module's table (one
    query, same contract) — the sign semantics live in
    :mod:`api.services.category_policy`.
    """
    policies = policy_module.load_policies(db)
    return {
        name: policy.accepts_allocations for name, policy in policies.items()
    }


def _category_bucket_map(db: Session) -> Dict[str, str]:
    """§12.7zo: category name → main bucket (deposit/payment/loan).

    The unbound fallback for the import-time transaction tag; a legacy
    row without a bucket reads ``"payment"`` (the column default).
    """
    rows = db.scalars(select(FinancialCategory)).all()
    return {row.name: str(row.bucket or "payment") for row in rows}


def _transfer_categories(db: Session) -> frozenset:
    """The names of every ``is_transfer`` category (S2 third sign class).

    §12.7zxp: a thin alias of the policy module's ``transfer_names``.
    """
    return policy_module.transfer_names(db)


#: §12.7c: the sign-mismatch sink category name (seeded in
#: ``api/seed.py``). A bank label whose app category carries the opposite
#: sign of the row resolves here instead of proposing a same-named
#: duplicate with the other sign.
REFUND_CATEGORY_NAME = "Refund"


def _refund_category(db: Session) -> Optional[str]:
    """The seeded Refund category name, or ``None`` when it was deleted."""
    row = db.scalar(
        select(FinancialCategory.name).where(
            FinancialCategory.name == REFUND_CATEGORY_NAME
        )
    )
    return str(row) if row is not None else None


def _sign_agnostic_names(db: Session) -> frozenset:
    """Every ``sign_agnostic`` category name (§12.7c: Refund et al.).

    §12.7zxp: a thin alias of the policy module's ``sign_agnostic_names``.
    """
    return policy_module.sign_agnostic_names(db)


#: Substrings (compared against the LOWERED description) that mark an
#: internal money movement (S2 detection path, D10). Matched before the
#: merchant rules so a payment/transfer description wins over a
#: coincidental spend merchant. ``"payment to card"`` covers the card
#: issuer's own payment description; ``"autopay"``/``"mobile pymt"``/
#: ``"mobile pmt"`` the Capital One family (the NFCU export spells it
#: "Pmt" — without this the card payment from checking missed the
#: transfer category); the transfer patterns the NFCU legs; ``"paid to"``
#: the NFCU outgoing-payment family (``Paid To - …``); ``"atm"``/
#: ``"withdrwl"`` the BOA cash withdrawals (§12.7zd — cash the user takes
#: out for spending, NOT a transfer between own accounts; the seeded rules
#: win by priority, this is the rule-less fallback only).
TRANSFER_PATTERNS: Tuple[str, ...] = (
    "payment to card",
    "autopay",
    "mobile pymt",
    "mobile pmt",
    "transfer from",
    "transfer to",
    "credit travel reward",
    "credit-travel reward",
    "paid to",
    "atm",
    "withdrwl",
)

#: §12.7zd: the built-in withdrawal patterns → the Withdrawals category.
#: Checked BEFORE :data:`TRANSFER_PATTERNS` so a rule-less import still
#: files an ATM withdrawal under Withdrawals (never Transfers).
WITHDRAWAL_PATTERNS: Tuple[str, ...] = ("atm", "withdrwl")


def _matches_withdrawal_pattern(description: str) -> bool:
    """True when the lowered description contains a withdrawal pattern."""
    lowered = description.lower()
    return any(pattern in lowered for pattern in WITHDRAWAL_PATTERNS)


def _matches_transfer_pattern(description: str) -> bool:
    """True when the lowered description contains a transfer pattern."""
    lowered = description.lower()
    return any(pattern in lowered for pattern in TRANSFER_PATTERNS)


def _resolve_transfer_category(
    db: Session, categories: Dict[str, bool]
) -> Optional[str]:
    """The canonical transfer category name (S2 detection path), or None.

    Prefers a category literally named ``"Transfers"``; otherwise the
    alphabetically-first ``is_transfer`` category. ``None`` when no
    transfer category exists yet (fresh DB before seeding refresh).
    """
    transfers = sorted(
        name for name in categories if name.lower() == "transfers"
    )
    if transfers:
        return transfers[0]
    names = sorted(_transfer_categories(db))
    return names[0] if names else None


def _suggest_category(
    db: Session,
    categories: Dict[str, bool],
    description: str,
    bank_category: str,
    amount: Decimal,
    rules: Optional[Sequence[MerchantRule]] = None,
    aliases: Optional[Dict[str, str]] = None,
    transfer_names: Optional[frozenset] = None,
    sign_agnostic_names: Optional[frozenset] = None,
) -> Tuple[Optional[str], Literal["bank", "mapped", "new", "rule", "fallback"]]:
    """Suggest a category for a row: bank mapping, merchant rule, fallback.

    Applies the §12.1 resolution table with ``row_is_income = amount > 0``.
    ``rules`` / ``aliases`` / ``transfer_names`` / ``sign_agnostic_names``
    may be pre-loaded (callers looping over many rows pass one shared set
    to avoid a per-row query); when ``None`` each is loaded from the
    database here. An empty ``bank_category`` keeps the unchanged behaviour
    (merchant rule → sign fallback).

    S2 (D10): a built-in transfer pattern in the description (``PAYMENT TO
    CARD``, ``AUTOPAY PYMT``, ``TRANSFER FROM``/``TRANSFER TO``, ``CREDIT
    TRAVEL REWARD``) resolves to the transfer category for EITHER sign —
    the deterministic detection path for card payments and internal
    transfers. A merchant rule whose target is a transfer category
    (``is_transfer``) also matches regardless of sign.

    §12.7zi: a rule match whose category carries the OPPOSITE sign of the
    row never wins — the commit path would 400 it. The first sign-
    compatible match wins; with none compatible the row falls to the Refund
    sink (sign-agnostic) instead of the mismatched category.
    """
    row_is_income = amount > ZERO
    transfers = _transfer_categories(db) if transfer_names is None else transfer_names
    transfer_name = _resolve_transfer_category(db, categories)
    refund_name = _refund_category(db)
    proposed: Optional[str] = None
    loaded_aliases: Dict[str, str] = (
        get_category_aliases(db) if aliases is None else aliases
    )
    if bank_category:
        proposed, source = resolve_bank_category(
            bank_category,
            categories,
            loaded_aliases,
            row_is_income,
            transfer_names=transfers,
            refund_name=refund_name,
        )
        if source != "new":
            # §12.7c sign-mismatch sink: the resolved category may carry
            # the OPPOSITE sign of the row (the card export flipped it —
            # e.g. a positive "Health Care" row against the payment-side
            # Healthcare category). File it under the seeded Refund
            # category instead of the sign-incompatible match. A transfer
            # target (``is_transfer``) is exempt — transfers accept
            # EITHER sign by design (D10), so they never "mismatch".
            if (
                refund_name is not None
                and proposed is not None
                and proposed != refund_name
                and proposed not in transfers
                and categories.get(proposed) is not None
                and categories[proposed] != row_is_income
            ):
                return refund_name, "mapped"
            return proposed, source
    lowered = description.lower()
    loaded_rules: Sequence[MerchantRule] = (
        list(db.scalars(select(MerchantRule)).all()) if rules is None else rules
    )
    matched = [rule for rule in loaded_rules if rule.pattern in lowered]
    matched.sort(key=lambda rule: (-rule.priority, -len(rule.pattern), rule.id))
    #: §12.7zi: the sign-aware rule chain. The commit path validates the
    #: row's sign against the category, so a payment-side rule target on a
    #: positive row (or an income-side target on a negative one) would 400
    #: at commit while the preview showed the row "ready". The first
    #: sign-compatible match wins in specificity order. When NO rule match
    #: is sign-compatible the row remembers the mismatch and falls to the
    #: built-in transfer detection (sign-safe) and then the Refund sink —
    #: the sign fallback's catchall would carry the opposite sign and 400
    #: at commit, so the sink takes the row instead. A row whose best match
    #: IS compatible never reaches the sink.
    sign_agnostic = (
        _sign_agnostic_names(db) if sign_agnostic_names is None else sign_agnostic_names
    )
    incompatible_matched = False
    for rule in matched:
        if rule.category not in categories:
            continue
        if (
            rule.category in transfers
            or rule.category in sign_agnostic
            or categories[rule.category] == row_is_income
        ):
            return rule.category, "rule"
        incompatible_matched = True
    # §12.7zd: the Withdrawals fallback — an ATM/withdrwl row files under
    # the seeded Withdrawals category even without a rule (the built-in
    # pattern), and NEVER under Transfers (cash the user spends, not an
    # internal transfer). Checked before the transfer-pattern fallback.
    # §12.7zi: Withdrawals is payment-side, so a POSITIVE "ATM … DEPOSIT"
    # row (the BOA debit statements carry them) would 400 at commit — the
    # mismatch sinks to the Refund sign instead (the same §12.7c
    # sign-mismatch destination the bank-label channel uses).
    if _matches_withdrawal_pattern(description):
        for name in sorted(categories):
            if name.lower() == "withdrawals":
                if (
                    not row_is_income
                    or refund_name is None
                    or refund_name not in categories
                    or refund_name in transfers
                ):
                    return name, "rule"
                return refund_name, "mapped"
    # Built-in transfer detection (D10): patterns win over the sign
    # fallback so a card payment is never filed as an expense. Transfers
    # accept EITHER sign by design, so this branch is always sign-safe.
    if transfer_name is not None and transfer_name in categories:
        if _matches_transfer_pattern(description):
            return transfer_name, "rule"
    if bank_category:
        # Step 5: the rule did not match; propose the bank label's category.
        # §12.7c sign-mismatch sink: when the label resolves to an existing
        # app category whose sign is the OPPOSITE of the row's sign (the
        # card export flipped it — e.g. "Airfare" expenses, or a refund
        # landing on a payment-side category), file the row under the
        # seeded Refund category instead of proposing a duplicate
        # category with the same name but the other sign.
        if proposed is not None and refund_name is not None:
            proposed_is_income = categories.get(proposed)
            if proposed_is_income is not None and proposed_is_income != row_is_income:
                return refund_name, "mapped"
        return proposed, "new" if proposed is not None else None
    # §12.7zi: the sign-mismatch sink. Every rule that matched the
    # description carries the OPPOSITE sign of the row (a negative Zelle
    # DEPOSIT row whose income rules lost to the built-in transfer
    # detection; a positive credit on a payment-side merchant family — the
    # HomeGoods refund shape) and no sign-safe channel claimed it. The sign
    # fallback would file the row under the opposite-signed catchall and
    # the commit would 400 it, so the Refund sink takes it instead (the
    # same destination the bank-label channel uses for a flipped sign).
    if (
        incompatible_matched
        and refund_name is not None
        and refund_name in categories
        and refund_name not in transfers
    ):
        return refund_name, "mapped"
    fallback_name = "Other Income" if row_is_income else "Other Expenses"
    if fallback_name in categories:
        return fallback_name, "fallback"
    for name in sorted(categories):
        if name in transfers:
            continue
        if categories[name] == row_is_income:
            return name, "fallback"
    return None, "fallback"


def resolve_bank_category(
    bank_category: str,
    categories: Mapping[str, bool],
    aliases: Mapping[str, str],
    row_is_income: bool,
    transfer_names: Optional[frozenset] = None,
    refund_name: Optional[str] = None,
) -> Tuple[str, Literal["bank", "mapped", "new"]]:
    """Resolve a bank-provided category label to an app category (§12.1).

    Deterministic, pure and AI-free. Resolution order (the spec table):

    1. A stored alias for the label's alias key whose target still exists
       **and** is sign-compatible with the row's amount.
    1b. An alias whose target is missing or sign-incompatible is ignored.
    2. Normalized equality with a sign-compatible app category → ``"bank"``;
       squashed equality (``"Health Care" == "Healthcare"``) → ``"mapped"``
       (the dry-run table's source for the squashed-equality case).
    3. Token-subset close match (either direction) among sign-compatible
       categories — fewest extra tokens, then alphabetical app name →
       ``"mapped"``.
    5. Otherwise propose a **new** category named after the bank label
       (whitespace-collapsed, truncated to the 80-char name limit) →
       ``"new"`` (step 4, the merchant rule, is applied by the caller
       before this proposal).

    ``transfer_names`` (S2) lists the ``is_transfer`` category names: a
    transfer target is sign-agnostic, so it satisfies ``compatible`` for
    either row sign. When the argument is ``None`` the transfer set is
    empty (the pre-S2 behaviour).

    ``refund_name`` (§12.7c) is the seeded Refund category: a
    sign-agnostic sink that satisfies ``compatible`` for EITHER sign, so a
    sign-flipped bank label (e.g. a positive "Health Care" row against the
    payment-side Healthcare category) resolves to Refund instead of
    proposing a duplicate. When ``None`` the sink is disabled (the
    pre-§12.7c behaviour).
    """
    transfers = transfer_names if transfer_names is not None else frozenset()

    def compatible(name: str) -> bool:
        if name in transfers:
            return True
        return categories.get(name) == row_is_income

    # §12.7c: when the refund sink exists, a bank label whose ONLY
    # counterpart among the app categories carries the OPPOSITE sign
    # (e.g. a positive "Health Care" row against the payment-side
    # Healthcare category) resolves to Refund instead of proposing a
    # duplicate category. The check runs AFTER the sign-compatible steps
    # below so a genuine same-sign match always wins.
    refund_match: Optional[str] = None
    if refund_name is not None and refund_name in categories:
        normalized_label = normalize_category_label(bank_category)
        squashed_label = squash_label(bank_category)
        bank_tokens = set(normalized_label.split()) if normalized_label else set()
        for name in sorted(categories):
            if name == refund_name or compatible(name):
                continue
            name_normalized = normalize_category_label(name)
            if name_normalized and (
                name_normalized == normalized_label
                or squash_label(name) == squashed_label
                or (
                    bank_tokens
                    and (
                        bank_tokens <= set(name_normalized.split())
                        or set(name_normalized.split()) <= bank_tokens
                    )
                )
            ):
                refund_match = refund_name
                break

    # Step 1 / 1b: alias lookup; an incompatible or dangling alias is ignored.
    alias_key = category_alias_key(bank_category)
    alias_target = aliases.get(alias_key)
    if alias_target is not None and alias_target in categories and compatible(
        alias_target
    ):
        return alias_target, "mapped"

    # Step 2: normalized equality catches "other" == "Other" → "bank".
    normalized = normalize_category_label(bank_category)
    if normalized:
        for name in sorted(categories):
            if compatible(name) and normalize_category_label(name) == normalized:
                return name, "bank"
    # Squashed equality catches "Health Care" == "Healthcare" → "mapped".
    squashed = squash_label(bank_category)
    if squashed:
        for name in sorted(categories):
            if compatible(name) and squash_label(name) == squashed:
                return name, "mapped"

    # Step 3: token-subset close match (either direction) among the
    # compatible categories; fewest extra tokens wins, ties alphabetical.
    bank_tokens = set(normalized.split()) if normalized else set()
    best: Optional[Tuple[int, str, str]] = None
    for name in sorted(categories):
        if not compatible(name) or not bank_tokens:
            continue
        name_tokens = set(normalize_category_label(name).split())
        if not name_tokens:
            continue
        extra = len(name_tokens - bank_tokens)
        if bank_tokens <= name_tokens or name_tokens <= bank_tokens:
            candidate = (extra, name, name)
            if best is None or candidate[:2] < best[:2]:
                best = candidate
    if best is not None:
        return best[1], "mapped"

    # §12.7c: no sign-compatible counterpart existed, but the label DOES
    # match an opposite-sign category — the sink wins over a duplicate
    # proposal (the caller's refund check covers the alias/rule paths).
    if refund_match is not None:
        return refund_match, "mapped"

    # Step 5: propose a new category named after the bank label.
    proposed = _collapse(bank_category)[:CATEGORY_NAME_MAX_LENGTH]
    return proposed, "new"


def import_hash(
    account: str, day: date, amount: Decimal, description: str
) -> str:
    """Deterministic content hash used to detect previously imported rows."""
    normalized_description = _HASH_WHITESPACE.sub(" ", description.strip())
    payload = "|".join(
        [
            account.strip().lower(),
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


def preview_import(db: Session, payload: ImportPreviewRequest) -> ImportPreviewResponse:
    """Parse a CSV into validated preview rows with categories and dup flags."""
    headers, raw_rows = _read_csv(payload.csv_text)
    mapping = _resolve_mapping(headers, payload.mapping)
    categories = _category_map(db)
    warnings: List[str] = []
    drafts: List[_PreviewDraft] = []
    hashes: List[str] = []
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
            row_hash = import_hash(payload.account, day, amount, description)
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
    for draft in drafts:
        if draft.errors or draft.row_hash is None:
            continue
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


#: The label forms that mean "an account of this kind" — the generic
#: export labels a user types when the file carries no account identity
#: (``Credit Card``, ``Debit``, ``Mortgage`` …). Matched against an
#: account's ``kind`` (first match wins; unnumbered accounts first so the
#: generic label never binds to a specific numbered card).
_KIND_LABELS: Dict[str, str] = {
    "credit card": "credit_card",
    "credit": "credit_card",
    "debit": "checking",
    "checking": "checking",
    "savings": "savings",
    "mortgage": "mortgage",
    "investment": "investment",
    "employer": "employer",
}


def _match_preview_account(
    db: Session, account_label: str
) -> Optional[AccountResponse]:
    """The existing account the CSV's label matches (S1 CSV analogue).

    Deterministic and fail-safe:
    1. A label carrying a 4+ digit run matches by normalized account number
       (D11), the strongest signal.
    2. Otherwise a label whose normalized form equals an account's
       ``institution`` or ``label`` matches that account.
    3. Otherwise a type-style label (``credit card`` / ``debit`` /
       ``mortgage`` …) matches the first account of that kind — unnumbered
       accounts first, then the list's own order.
    4. Failing that, institution+label matching where the account's own
       number is empty (a blank never collides with a numbered account).

    ``None`` when nothing matches (the review UI offers select-existing or
    create-new).
    """
    from api.services import accounts as accounts_service

    label = account_label.strip()
    if not label:
        return None
    accounts = accounts_service.list_accounts(db)
    digits = accounts_service.normalize_account_number(label)
    if len(digits) >= 4:
        for account in accounts:
            if (
                accounts_service.normalize_account_number(
                    account.account_number
                )
                == digits
            ):
                return AccountResponse.model_validate(account)
        # A numbered label that matches nothing falls through to the
        # institution/label match below rather than stopping at None.
    normalized_label = _collapse_label(label).lower()
    for account in accounts:
        if normalized_label in (
            _collapse_label(account.institution).lower(),
            _collapse_label(account.label).lower(),
        ):
            return AccountResponse.model_validate(account)
    kind = _KIND_LABELS.get(normalized_label)
    if kind is not None:
        ranked = sorted(
            (account for account in accounts if account.kind == kind),
            key=lambda account: (
                accounts_service.normalize_account_number(account.account_number)
                != ""
            ),
        )
        if ranked:
            return AccountResponse.model_validate(ranked[0])
    match = accounts_service.find_account(db, label, "")
    return AccountResponse.model_validate(match) if match is not None else None


def _resolve_commit_account(db: Session, label: str) -> Optional[Account]:
    """Resolve-or-create the account an import label names (§12.7zxy).

    The MANDATORY binding the commit path applies: a row with no
    ``account_id`` of its own binds to the request-level account — which
    is no longer just the payload's ``account_id`` when given, but the
    label resolved through the SAME chain the document commit uses
    (:func:`api.services.process_doc._auto_create_account`'s contract,
    fail-safe and deterministic):

    1. :func:`_match_preview_account`'s existing match (the number/
       institution/label/type-label signals) — a label the preview
       already matched never duplicates;
    2. ``spec_from_label`` → reuse-or-create (the D11 parser's
       institution/kind/number; ``kind`` defaults to ``"other"`` — the
       escape hatch for a label the parser cannot place);
    3. ``None`` — the label carries no parsable spec at all (the rows
       stay unbound for the Banking-settings backfill).

    Returns the ORM :class:`Account` (or ``None`` when unresolvable);
    creation failures degrade to ``None`` (a bad label never fails the
    whole commit). Lazily imports the accounts service for the same
    cycle reason :func:`_match_preview_account` does (accounts imports
    process_csv at module level).
    """
    from api.services import accounts as accounts_service

    matched = _match_preview_account(db, label)
    if matched is not None:
        return db.get(Account, matched.id)
    spec = accounts_service.spec_from_label(label)
    if spec is None:
        return None
    number = accounts_service.normalize_account_number(spec.account_number)
    existing = accounts_service.find_account(db, spec.institution, number)
    if existing is None:
        existing = accounts_service.find_account(db, label, "")
    if existing is not None:
        return existing
    try:
        return accounts_service.create_account(
            db,
            AccountCreate(
                institution=spec.institution,
                kind=spec.kind,  # type: ignore[arg-type]
                account_number=spec.account_number,
                label=spec.label,
                display_name=spec.display_name,
                # The asset default is kind-aware (the same contract as
                # the document path's auto-create): a credit card /
                # mortgage is money OWED, not cash on hand.
                is_asset=spec.kind not in ("credit_card", "mortgage"),
                notes="Auto-created from an imported CSV/statement label.",
            ),
        )
    except ValueError:
        return None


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


def _collapse_label(value: str) -> str:
    """Collapse internal whitespace runs to single spaces and strip ends."""
    return " ".join(value.strip().split())


@dataclass
class _PlannedRow:
    """One row the commit would insert — every derivation pre-computed.

    The shared plan unit between :func:`commit_import` and :func:`process_import`:
    the same validation, dedupe, bucket derivation and transfer pairing run
    once, and both paths read the SAME result — the processed review grid
    shows exactly what the commit will do (the user's 2026-12-24 ask).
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
        row_hash = import_hash(payload.account, row.date, amount, row.description)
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
    seen: Counter[str] = Counter()
    skipped_lines: List[int] = []
    planned: List[_PlannedRow] = []
    insertable: List[_PlannedRow] = []
    for row, amount, row_hash in validated:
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
            bucket=_transaction_bucket(
                row_account,
                amount,
                category_buckets.get(row.category.strip()),
            ),
            # §12.7zr: the row-level leg override (the Edit Selected
            # dialog) seeds the row's leg BEFORE the pairing stamp — the
            # explicit leg wins; an unset one stays null and the pair
            # pass below stamps it. ``leg_seeded`` records that the value
            # is the USER's (not a later pairing stamp), so the
            # cross-group pairing pass can tell the two apart.
            leg=row.leg,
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


def pair_legs(
    db: Session,
    legs: Sequence[Transaction],
    *,
    cross_account: bool = False,
) -> List[int]:
    """Pair transfer legs into Transfer rows, whichever commit made them.

    Cross-group variant of :func:`derive.link_pairs`'s body (S2): the
    leg transactions are already flushed and may come from SEPARATE
    commits (e.g. one NFCU combined statement splits its checking/savings
    legs into one batch per account). Legs are grouped by
    ``(date, abs(amount))``: a group with exactly two legs becomes one
    Transfer. The outflow/from leg is the NEGATIVE one (money leaves),
    matching :func:`commit_import`'s sign convention; when both legs
    share a sign the deterministic id-order fallback picks the first
    (the golden fixture pins that path for same-sign statement legs).
    A group with a surplus leg leaves the surplus unpaired. Legs already
    carrying a ``transfer_pair_id`` are skipped (only fresh, unpaired
    legs are considered). Returns the created Transfer ids.

    ``cross_account=True`` (§12.7zxh) runs the statement-level REPAIR
    instead: every leg of a key is a candidate (paired legs included —
    the per-group commits paired greedily WITHIN each account), the
    cross-account money move wins the key via
    :func:`derive.cross_account_pair_plan`, the displaced same-account
    leg unlinks with the neutral ``transfer`` stamp, and the Transfer
    row is REPOINTED (reused, never orphaned). Legs whose pair partner
    sits outside the input group (an earlier commit) are frozen.
    """
    keys: Dict[Tuple[date, Decimal], List[Transaction]] = defaultdict(list)
    if cross_account:
        for transaction in legs:
            amount = parse_decimal(transaction.amount, field="transactions.amount")
            keys[(transaction.date.date(), abs(amount))].append(transaction)
        transfer_ids: List[int] = []
        for (_day, _amount), group in keys.items():
            transfer_ids.extend(_repair_key_cross_account(db, group))
        return transfer_ids
    for transaction in legs:
        if transaction.transfer_pair_id is not None:
            continue
        amount = parse_decimal(transaction.amount, field="transactions.amount")
        keys[(transaction.date.date(), abs(amount))].append(transaction)
    transfer_ids = []
    for (_day, _amount), group in keys.items():
        if len(group) != 2:
            continue

        def _pair_sort_key(row: Transaction) -> Tuple[int, int, str]:
            row_amount = parse_decimal(row.amount, field="transactions.amount")
            # Negative leg first = money leaves = outflow/from; equal-sign
            # groups keep the historical id-order determinism.
            return (0 if row_amount < ZERO else 1, row.id, row.description or "")

        group.sort(key=_pair_sort_key)
        outflow_leg, inflow_leg = group
        amount = parse_decimal(outflow_leg.amount, field="transactions.amount")
        transfer = Transfer(
            from_account_id=outflow_leg.account_id,
            to_account_id=inflow_leg.account_id,
            amount=abs(money(amount, field="transactions.amount")),
            transfer_date=outflow_leg.date,
            note=outflow_leg.description,
        )
        db.add(transfer)
        db.flush()
        outflow_leg.transfer_pair_id = transfer.id
        inflow_leg.transfer_pair_id = transfer.id
        outflow_leg.direction = derive.LEG_OUTFLOW
        inflow_leg.direction = derive.LEG_INFLOW
        transfer_ids.append(transfer.id)
    return transfer_ids


def _repair_key_cross_account(
    db: Session, group: Sequence[Transaction]
) -> List[int]:
    """§12.7zxh: re-pair one ``(date, abs(amount))`` key's legs, cross-account first.

    The statement's per-group commits pair greedily WITHIN each account;
    this pass repairs the result — the cross-account money move (the
    savings outflow ↔ the checking inflow) wins the key, the displaced
    same-account leg unlinks with the neutral ``transfer`` stamp, and
    the Transfer row is REPOINTED (the outflow leg's existing Transfer
    survives with the new pair; a Transfer whose every leg left is
    deleted, so no orphan rows remain). Legs whose pair partner sits
    outside the group (an earlier commit) are frozen — this pass never
    steals across commits.
    """
    if len(group) < 2:
        return []
    member_ids = {transaction.id for transaction in group}
    # Freeze legs whose partner sits outside this group: their pair
    # belongs to an earlier commit and this pass must not disturb it.
    members: List[Transaction] = []
    for transaction in group:
        if transaction.transfer_pair_id is not None:
            partners = db.scalars(
                select(Transaction).where(
                    Transaction.transfer_pair_id == transaction.transfer_pair_id
                )
            ).all()
            if any(
                partner.id != transaction.id and partner.id not in member_ids
                for partner in partners
            ):
                continue
        members.append(transaction)
    if len(members) < 2:
        return []
    plans = derive.cross_account_pair_plan(
        [
            (
                parse_decimal(member.amount, field="transactions.amount"),
                member.account_id,
                member.direction
                if member.direction in (derive.LEG_OUTFLOW, derive.LEG_INFLOW)
                else None,
            )
            for member in members
        ]
    )
    # Remember each member's current Transfer (for the repoint), then
    # detach every candidate — the plans re-stamp from scratch.
    old_transfer_ids: Dict[int, Optional[int]] = {
        index: member.transfer_pair_id for index, member in enumerate(members)
    }
    for member in members:
        member.transfer_pair_id = None
    transfer_ids: List[int] = []
    paired_indexes: set = set()
    for out_index, in_index in plans:
        out_leg = members[out_index]
        in_leg = members[in_index]
        amount = parse_decimal(out_leg.amount, field="transactions.amount")
        transfer: Optional[Transfer] = None
        if old_transfer_ids[out_index] is not None:
            # The outflow leg's existing Transfer is REPOINTED to the new
            # pair — its displaced partner unlinks below; no orphan row.
            transfer = db.get(Transfer, old_transfer_ids[out_index])
        if transfer is None:
            transfer = Transfer(
                from_account_id=out_leg.account_id,
                to_account_id=in_leg.account_id,
                amount=abs(money(amount, field="transactions.amount")),
                transfer_date=out_leg.date,
                note=out_leg.description,
            )
            db.add(transfer)
            db.flush()
        else:
            transfer.from_account_id = out_leg.account_id
            transfer.to_account_id = in_leg.account_id
            transfer.amount = abs(money(amount, field="transactions.amount"))
            transfer.transfer_date = out_leg.date
            transfer.note = out_leg.description
        out_leg.transfer_pair_id = transfer.id
        in_leg.transfer_pair_id = transfer.id
        out_leg.direction = derive.LEG_OUTFLOW
        in_leg.direction = derive.LEG_INFLOW
        transfer_ids.append(transfer.id)
        paired_indexes.add(out_index)
        paired_indexes.add(in_index)
    # The displaced legs: unpaired, neutral stamp.
    for index, member in enumerate(members):
        if index not in paired_indexes:
            member.transfer_pair_id = None
            member.direction = derive.LEG_TRANSFER
    # Old Transfers whose every leg left are deleted (no orphan rows).
    for transfer_id in {
        tid for tid in old_transfer_ids.values() if tid is not None
    }:
        remaining = db.scalars(
            select(Transaction).where(Transaction.transfer_pair_id == transfer_id)
        ).all()
        if not remaining:
            stale = db.get(Transfer, transfer_id)
            if stale is not None:
                db.delete(stale)
    return transfer_ids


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
# Merchant rules
# ---------------------------------------------------------------------------


def _normalize_pattern(pattern: str) -> str:
    normalized = _collapse(pattern.lower())
    if not normalized:
        raise ValueError("Rule pattern must not be blank")
    if len(normalized) > 120:
        raise ValueError("Rule pattern must be at most 120 characters")
    return normalized


def _rule_pattern_taken(
    db: Session, pattern: str, exclude_id: Optional[int] = None
) -> bool:
    stmt = select(MerchantRule.id).where(MerchantRule.pattern == pattern)
    if exclude_id is not None:
        stmt = stmt.where(MerchantRule.id != exclude_id)
    return db.scalars(stmt).first() is not None


def _validate_rule_category(db: Session, category: str) -> str:
    name = category.strip()
    if _category_map(db).get(name) is None:
        raise ValueError(f"Unknown category: {name}")
    return name


def list_rules(db: Session) -> List[MerchantRule]:
    stmt = select(MerchantRule).order_by(
        MerchantRule.priority.desc(),
        MerchantRule.pattern.asc(),
        MerchantRule.id.asc(),
    )
    return list(db.scalars(stmt).all())


def create_rule(db: Session, payload: MerchantRuleCreate) -> MerchantRule:
    pattern = _normalize_pattern(payload.pattern)
    category = _validate_rule_category(db, payload.category)
    if _rule_pattern_taken(db, pattern):
        raise RuleConflictError(f"A rule for '{pattern}' already exists")
    rule = MerchantRule(
        pattern=pattern, category=category, priority=payload.priority
    )
    db.add(rule)
    db.commit()
    db.refresh(rule)
    return rule


def update_rule(
    db: Session, rule_id: int, payload: MerchantRuleUpdate
) -> Optional[MerchantRule]:
    rule = db.get(MerchantRule, rule_id)
    if rule is None:
        return None
    if payload.pattern is None and payload.category is None and payload.priority is None:
        raise ValueError("Provide at least one of pattern, category, priority")
    if payload.pattern is not None:
        pattern = _normalize_pattern(payload.pattern)
        if _rule_pattern_taken(db, pattern, exclude_id=rule.id):
            raise RuleConflictError(f"A rule for '{pattern}' already exists")
        rule.pattern = pattern
    if payload.category is not None:
        rule.category = _validate_rule_category(db, payload.category)
    if payload.priority is not None:
        rule.priority = payload.priority
    rule.updated_at = datetime.now(UTC)
    db.commit()
    db.refresh(rule)
    return rule


def delete_rule(db: Session, rule_id: int) -> bool:
    rule = db.get(MerchantRule, rule_id)
    if rule is None:
        return False
    db.delete(rule)
    db.commit()
    return True


def rerun_rule_engine(
    db: Session, *, only_rule_id: Optional[int] = None
) -> RerunRuleEngineResult:
    """Re-apply the merchant-rule engine to every existing transaction (§12.7y).

    The Banking-settings "Re-run rules" action: when the rule set changes
    (new seeded families, an edited/created rule, a new category), the
    user should not have to re-import statements to see existing rows
    re-categorize.

    Guard contract (no provenance column exists, so the engine never
    overwrites a substantive choice): a row is re-categorized when a rule
    matches AND the row currently sits in a fallback catchall
    (``Other Expenses`` / ``Uncategorized`` — where undecided rows land
    from the sign fallback, or after their category was deleted). Any
    other current category — a manual edit, a per-row override, a bank
    label, a previous rule target — is a deliberate choice the engine
    keeps. A rule-matched row outside a catchall is counted as ``skipped``
    so the UI can show what the run saw.

    ``only_rule_id`` narrows the re-run to rows matching that one rule's
    pattern (the per-rule "re-apply" path); ``None`` runs over every row.
    The result carries the counts for the toast/summary UI.
    """
    categories = _category_map(db)
    rules = list(db.scalars(select(MerchantRule)).all())
    if only_rule_id is not None:
        rules = [rule for rule in rules if rule.id == only_rule_id]
    aliases = get_category_aliases(db)
    transfers = _transfer_categories(db)
    sign_agnostic_names = _sign_agnostic_names(db)
    #: The catchall categories a rule-matched row may be re-tagged out of.
    #: Rows land here from the sign fallback (imports) or a deleted
    #: category (delete-without-replacement); both are "undecided" rows
    #: the engine is allowed to refine.
    catchalls = {"Other Expenses", "Uncategorized"}
    rows = db.scalars(select(Transaction)).all()
    updated = 0
    skipped = 0
    for transaction in rows:
        # The bank channel is unavailable here (transactions store no
        # bank label), so this runs the import chain minus the bank step:
        # merchant rules first, then the built-in transfer patterns, then
        # the sign fallback.
        suggestion, source = _suggest_category(
            db,
            categories,
            transaction.description,
            "",
            transaction.amount,
            rules=rules,
            aliases=aliases,
            transfer_names=transfers,
            sign_agnostic_names=sign_agnostic_names,
        )
        if suggestion is None or suggestion == transaction.category:
            skipped += 1
            continue
        in_catchall = transaction.category in catchalls
        orphaned = transaction.category not in categories
        if source == "rule" and (in_catchall or orphaned):
            # A rule claims an undecided row (catchall) or repairs an
            # orphan (its category was deleted) — re-tag it.
            transaction.category = suggestion
            updated += 1
        elif orphaned:
            # No rule claimed it, but its category no longer exists — the
            # chain's suggestion (transfer pattern / fallback) repairs it.
            transaction.category = suggestion
            updated += 1
        else:
            skipped += 1
    db.commit()
    return RerunRuleEngineResult(
        updated=updated,
        skipped=skipped,
        rules_evaluated=len(rules),
        message=(
            f"{updated} transaction{'s' if updated != 1 else ''} re-categorized"
            f" by {len(rules)} rule{'s' if len(rules) != 1 else ''}"
        ),
    )


# ---------------------------------------------------------------------------
# §12.7y-next: the AI-proposes-a-category-and-rule approval flow
# ---------------------------------------------------------------------------


#: The catchall categories the re-run engine re-tags out of (the same set
#: :func:`rerun_rule_engine` uses — duplicated here because the accept path
#: counts its own re-run delta; keep the two in sync).
_ACCEPT_CATCHALLS = frozenset({"Other Expenses", "Uncategorized"})

#: Up to this many example descriptions per proposed family (the gate's
#: context stays small; the UI shows the same count).
_MAX_SUGGESTION_EXAMPLES = 3


def _unruled_families(
    db: Session,
    payload: AiCategorySuggestionRequest,
) -> List[Tuple[str, Decimal, List[str]]]:
    """Group the preview's UNRULED rows into (sign, descriptions) families.

    Re-parses the CSV (the same mapping resolution as
    :func:`preview_import`) and keeps only the rows the chain could NOT
    claim: no merchant rule matched, no built-in transfer pattern hit, no
    bank label resolved, and no alias mapped it — i.e. the rows that would
    land in the sign fallback (or a proposed-new bank label with no
    decision yet). Each family is ``(sign_key, amount_of_first_row,
    descriptions)`` where ``sign_key`` is ``"income"``/``"payment"`` from
    the FIRST row's sign. Rows with parse errors or duplicates are skipped
    (the family is about merchant identity, not row validity).

    Descriptions are de-duplicated and capped; a family with a single
    description is still a family (the model decides whether it is one).
    """
    headers, raw_rows = _read_csv(payload.csv_text)
    mapping = _resolve_mapping(headers, payload.mapping)
    rows: List[Tuple[Optional[date], str, Decimal, str]] = []
    for _line, values in raw_rows:
        day = _parse_date(values.get(mapping["date"] or "", ""))
        description = _collapse(values.get(mapping["description"] or "", ""))
        if day is None or not description:
            continue
        amount = _row_amount(values, mapping, [])
        if amount is None:
            continue
        bank_category = (
            values.get(mapping["category"] or "", "").strip()
            if mapping["category"]
            else ""
        )
        rows.append((day, description, amount, bank_category))
    return _unruled_families_for_rows(db, rows)


def _unruled_families_for_rows(
    db: Session,
    rows: List[Tuple[Optional[date], str, Decimal, str]],
) -> List[Tuple[str, Decimal, List[str]]]:
    """The shared family grouping for BOTH suggest sources (§12.7zh-next).

    Each input row is ``(day, description, amount, bank_category)`` where
    ``bank_category`` is the row's bank-provided category ("" when none —
    the CSV's Category column or the statement's per-row override). The
    unruled test is identical for both pipelines: run the chain's
    non-bank steps and keep the row when NOTHING claimed it (a rule, a
    transfer pattern, a bank label or an alias would have). The CSV path
    feeds parsed CSV rows here; the statements path feeds
    ``BankStatementFields.rows`` directly (the same cells the commit's
    imports bridge sees), so the proposals are consistent across pipelines.
    """
    categories = _category_map(db)
    rules = list(db.scalars(select(MerchantRule)).all())
    try:
        aliases = get_category_aliases(db)
    except Exception:
        aliases = {}
    transfers = _transfer_categories(db)
    sign_agnostic_names = _sign_agnostic_names(db)

    families: Dict[Tuple[str, str], List[str]] = {}
    amounts: Dict[Tuple[str, str], Decimal] = {}
    for _day, description, amount, bank_category in rows:
        # The unruled test: run the chain's non-bank steps and keep the row
        # when NOTHING claimed it (a rule, a transfer pattern, a bank label
        # or an alias would have).
        _suggestion, source = _suggest_category(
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
        if source not in ("fallback", "new"):
            # A rule, a bank label, a mapped alias or a transfer pattern
            # already claimed this row — the AI does not re-propose it.
            continue
        sign_key = "income" if amount > ZERO else "payment"
        key = (sign_key, _collapse_label(description).lower())
        if key not in families:
            families[key] = []
            amounts[key] = amount
        if len(families[key]) < 40:
            families[key].append(description)
    return [
        (sign_key, amounts[key], descriptions)
        for (sign_key, _description), descriptions in families.items()
    ]


def _summarize_gate_context(
    families: List[Tuple[str, Decimal, List[str]]],
    categories: Dict[str, bool],
) -> str:
    """The structured user-message the category gate receives."""
    lines = [
        "Unruled description families (no merchant rule, alias, bank label",
        "or transfer pattern claimed these rows):",
        "",
    ]
    for sign_key, amount, descriptions in families:
        rows = [f"{description} ({amount})" for description in descriptions]
        lines.append(
            f"- {sign_key} family (example amount {amount}): " + "; ".join(rows)
        )
    lines.append("")
    lines.append("Existing category names (prefer one of these):")
    lines.append(", ".join(sorted(categories)))
    return "\n".join(lines)


def _validate_ai_suggestions(
    db: Session,
    raw: List[Dict[str, Any]],
    families: List[Tuple[str, Decimal, List[str]]],
) -> List[Dict[str, Any]]:
    """Validate the LLM's raw suggestion dicts against the deterministic truth.

    Drops a proposal when: its pattern is not a substring of ANY family's
    descriptions (the model invented a token); its category exists but is
    the WRONG sign (a payment rule aimed at an income category — the
    commit path would 400 it); or its category is new but the family it
    serves is a sign-mismatch for the proposal's ``is_income``. The
    surviving proposals carry the family's example descriptions attached
    (the UI shows them) and the normalized pattern.

    Returns the validated proposals in the model's order (deterministic).
    """
    categories = _category_map(db)
    validated: List[Dict[str, Any]] = []
    for raw_suggestion in raw:
        if not isinstance(raw_suggestion, dict):
            continue
        pattern = _collapse(str(raw_suggestion.get("pattern", ""))).lower()
        category = _collapse(str(raw_suggestion.get("category", "")))
        if not pattern or not category:
            continue
        create_category = bool(raw_suggestion.get("create_category", False))
        is_income = bool(raw_suggestion.get("is_income", False))
        reason = _collapse(str(raw_suggestion.get("reason", "")))
        # The pattern must be a substring of at least one family's
        # descriptions — the model never invents a merchant token.
        matched_descriptions: List[str] = []
        for _sign_key, _amount, descriptions in families:
            for description in descriptions:
                if pattern in _collapse(description).lower():
                    matched_descriptions.append(_collapse(description))
        if not matched_descriptions:
            continue
        # The category must exist OR be new; a new category is fine.
        if not create_category and category not in categories:
            continue
        # An EXISTING category must carry the proposal's sign (the commit
        # path 400s a cross-sign category). A transfer/sign-agnostic
        # category is exempt — it accepts either sign.
        category_exists = category in categories
        if (
            category_exists
            and categories[category] != is_income
            and category not in _transfer_categories(db)
            and category not in _sign_agnostic_names(db)
        ):
            continue
        # Attach the examples the pattern actually matched (capped).
        seen: set[str] = set()
        examples: List[str] = []
        for description in matched_descriptions:
            if description in seen:
                continue
            seen.add(description)
            examples.append(description)
            if len(examples) >= _MAX_SUGGESTION_EXAMPLES:
                break
        validated.append(
            {
                "pattern": pattern,
                "category": category,
                "create_category": create_category,
                "is_income": is_income,
                "examples": examples,
                "reason": reason,
            }
        )
    return validated


def _statement_suggestion_rows(
    payload: AiCategorySuggestionRequest,
) -> List[Tuple[Optional[date], str, Decimal, str]]:
    """Convert the statements-pipeline suggest rows into the family core.

    Each row becomes ``(day, description, amount, bank_category)``: the
    date/amount parse with the same helpers the CSV path uses (an
    unparseable cell skips the row — the family is about merchant
    identity), the description collapses, and the row's category choice
    (the review UI's per-row override) rides as the bank category — a
    non-empty choice claims the row at the chain's bank step, exactly like
    a CSV's Category column, so an overridden row is never re-proposed.
    """
    rows: List[Tuple[Optional[date], str, Decimal, str]] = []
    for row in payload.rows:
        day = _parse_date(row.date)
        description = _collapse(row.description)
        if day is None or not description:
            continue
        amount = _parse_amount(row.amount)
        if amount is None:
            continue
        rows.append((day, description, amount, row.category.strip()))
    return rows


def _propose_for_rows(
    db: Session,
    rows: List[Tuple[Optional[date], str, Decimal, str]],
) -> AiCategorySuggestionResponse:
    """The shared gate call for BOTH process-enrichment sources (§12.7zv).

    Groups ``rows`` into unruled families (:func:`_unruled_families_for_rows`),
    runs the SAME category gate + validation chain
    :func:`propose_category_suggestion` applies, and returns the validated
    proposals (empty + the fail-safe error on any LLM failure). The CSV
    process path feeds its ``ProcessedInputRow``s here; the documents
    process path feeds its per-group bridge rows. The statements suggest
    path keeps its own ``_unruled_families`` CSV-parse entry.
    """
    families = _unruled_families_for_rows(db, rows)
    if not families:
        return AiCategorySuggestionResponse(suggestions=[], error="")

    from ai import gate as ai_gate  # lazy: keeps this module LLM-free on import
    from api.config import get_settings

    settings = get_settings()
    context = _summarize_gate_context(families, _category_map(db))
    result = ai_gate.ask_category_gate(
        context,
        model=settings.llm_model,
        timeout=settings.llm_timeout,
    )
    if not result.ok:
        return AiCategorySuggestionResponse(
            suggestions=[], error=result.error or "Category gate failed"
        )
    raw = [item.model_dump() for item in result.suggestions]
    validated = _validate_ai_suggestions(db, raw, families)
    return AiCategorySuggestionResponse(
        suggestions=[AiCategorySuggestion(**item) for item in validated]
    )


def propose_category_suggestion(
    db: Session, payload: AiCategorySuggestionRequest
) -> AiCategorySuggestionResponse:
    """Propose category + merchant-rule pairings for the unruled rows (§12.7y-next).

    The AI-proposes half of the approval flow. Deterministic side: the
    preview's unruled families (no rule/alias/label/transfer claimed them)
    — from the CSV text (``csv_text``) or the statements pipeline's rows
    (``rows``, §12.7zh-next). The LLM side: one gate call proposes a rule
    pattern + category per family, validated against the descriptions (the
    pattern must be a substring) and the category set (an existing
    sign-compatible name, or a new category the accept path creates). Every
    failure mode degrades to an empty suggestion list with the fail-safe
    error — a missing LLM never invents a rule; the UI falls back to the
    manual create/map path.
    """
    if payload.csv_text.strip() != "":
        families = _unruled_families(db, payload)
        if not families:
            return AiCategorySuggestionResponse(suggestions=[], error="")
        return _propose_for_families(db, families)
    return _propose_for_rows(db, _statement_suggestion_rows(payload))


def _propose_for_families(
    db: Session,
    families: List[Tuple[str, Decimal, List[str]]],
) -> AiCategorySuggestionResponse:
    """The gate-call tail of :func:`_propose_for_rows` (families already known).

    Used by the CSV-text suggest path: the families come from
    :func:`_unruled_families` (a full CSV re-parse), which the shared
    row-based helper cannot reuse.
    """
    from ai import gate as ai_gate  # lazy: keeps this module LLM-free on import
    from api.config import get_settings

    settings = get_settings()
    context = _summarize_gate_context(families, _category_map(db))
    result = ai_gate.ask_category_gate(
        context,
        model=settings.llm_model,
        timeout=settings.llm_timeout,
    )
    if not result.ok:
        return AiCategorySuggestionResponse(
            suggestions=[], error=result.error or "Category gate failed"
        )
    raw = [item.model_dump() for item in result.suggestions]
    validated = _validate_ai_suggestions(db, raw, families)
    return AiCategorySuggestionResponse(
        suggestions=[AiCategorySuggestion(**item) for item in validated]
    )


def _create_category_for_accept(
    db: Session, name: str, is_income: bool
) -> bool:
    """Create the category when missing; True when a NEW row was inserted.

    A duplicate under the trimmed/collapsed/lowercased equality is ignored
    (the accept is idempotent — the user may accept twice). Returns whether
    this call created the category.
    """
    from api.services import tracker as tracker_service

    collapsed = _collapse(name)
    name_key = _collapse(collapsed).lower()
    for existing in db.scalars(select(FinancialCategory)).all():
        if _collapse(existing.name).lower() == name_key:
            return False
    tracker_service.create_category(
        db,
        CategoryCreate(name=collapsed, description="", is_income=is_income),
    )
    return True


def accept_category_suggestion(
    db: Session, payload: CategorySuggestionAcceptRequest
) -> CategorySuggestionAcceptResult:
    """Seed one approved proposal: the category (optional) + the rule (§12.7y-next).

    The approve half of the approval flow. Order matters: the category is
    created FIRST (idempotent — a duplicate name is ignored) so every
    rule's target exists, then each pattern is seeded (a duplicate pattern
    is not an error — the category is the guarantee). The rule engine then
    re-runs ONCE with the newly created rules only (:func:`rerun_rule_engine`'s
    catchall/orphan guard): rows already sitting in a catchall that a new
    rule claims are re-categorized; deliberate choices are kept.
    """
    category_created = False
    if payload.create_category:
        category_created = _create_category_for_accept(
            db, payload.category, payload.is_income
        )
    # The category must exist by now (created above, or already there).
    category = _validate_rule_category(db, payload.category)

    new_rule_ids: List[int] = []
    seeded_rule: Optional[MerchantRule] = None
    for raw_pattern in payload.patterns:
        pattern = _normalize_pattern(raw_pattern)
        if _rule_pattern_taken(db, pattern):
            continue
        rule = create_rule(db, MerchantRuleCreate(pattern=pattern, category=category))
        new_rule_ids.append(rule.id)
        seeded_rule = rule

    rerun_updated = 0
    if len(new_rule_ids) == 1:
        rerun = rerun_rule_engine(db, only_rule_id=new_rule_ids[0])
        rerun_updated = rerun.updated
    elif new_rule_ids:
        # Multiple patterns: re-run each in turn (the engine is idempotent
        # and the guard contract keeps deliberate choices).
        for rule_id in new_rule_ids:
            rerun = rerun_rule_engine(db, only_rule_id=rule_id)
            rerun_updated += rerun.updated

    return CategorySuggestionAcceptResult(
        category_created=category_created,
        category=category,
        rule=(MerchantRuleResponse.model_validate(seeded_rule) if seeded_rule is not None else None),
        rerun_updated=rerun_updated,
    )
