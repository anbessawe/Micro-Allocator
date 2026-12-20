"""CSV bank statement preview, dedupe and commit plus merchant rules.

Every amount is parsed into :class:`decimal.Decimal` (ROUND_HALF_UP cents);
floats never enter the math. Parsing is deterministic and AI-free; the same
preview/commit/dedupe plumbing is intended to be reused by document imports.
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, time, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Dict, List, Literal, Optional, Sequence, Tuple

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from api.database import money, parse_decimal
from api.models import FinancialCategory, ImportBatch, MerchantRule, Transaction
from api.schemas import (
    MAX_IMPORT_ROWS,
    ImportCommitRequest,
    ImportCommitResult,
    ImportCommitRow,
    ImportMapping,
    ImportPreviewRequest,
    ImportPreviewResponse,
    ImportPreviewRow,
    MerchantRuleCreate,
    MerchantRuleUpdate,
)

ZERO = Decimal("0.00")
CENT = Decimal("0.01")
IMPORT_SOURCE = "CSV Import"
#: Source label for transactions committed through the bank-statement
#: document path (``api.services.documents._commit_bank``), which shares the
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


def _category_map(db: Session) -> Dict[str, bool]:
    rows = db.scalars(select(FinancialCategory)).all()
    return {row.name: bool(row.is_income) for row in rows}


def _suggest_category(
    db: Session,
    categories: Dict[str, bool],
    description: str,
    bank_category: str,
    amount: Decimal,
    rules: Optional[Sequence[MerchantRule]] = None,
) -> Tuple[Optional[str], Literal["bank", "rule", "fallback"]]:
    """Suggest a category for a row: bank category, merchant rule, fallback.

    ``rules`` may be a pre-loaded sequence of merchant rules (callers looping
    over many rows pass one shared list to avoid a per-row query). When
    ``None``, the rules are loaded from the database here.
    """
    if bank_category and bank_category in categories:
        return bank_category, "bank"
    lowered = description.lower()
    loaded_rules: Sequence[MerchantRule] = (
        list(db.scalars(select(MerchantRule)).all()) if rules is None else rules
    )
    matched = [rule for rule in loaded_rules if rule.pattern in lowered]
    matched.sort(key=lambda rule: (-rule.priority, -len(rule.pattern), rule.id))
    for rule in matched:
        if rule.category in categories:
            return rule.category, "rule"
    fallback_name = "Other Income" if amount > ZERO else "Other Expenses"
    if fallback_name in categories:
        return fallback_name, "fallback"
    is_income = amount > ZERO
    for name in sorted(categories):
        if categories[name] == is_income:
            return name, "fallback"
    return None, "fallback"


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
    category_source: Literal["bank", "rule", "fallback"]
    row_hash: Optional[str]
    errors: List[str] = field(default_factory=list)
    duplicate: bool = False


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
        category_source: Literal["bank", "rule", "fallback"] = "fallback"
        row_hash: Optional[str] = None
        if day is not None and amount is not None and description:
            bank_category = (
                values.get(mapping["category"] or "", "").strip()
                if mapping["category"]
                else ""
            )
            category, category_source = _suggest_category(
                db, categories, description, bank_category, amount, rules=rules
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
                row_hash=row_hash,
                errors=errors,
            )
        )

    existing = _existing_hash_counts(db, hashes)
    seen: Counter[str] = Counter()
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
                duplicate=draft.duplicate,
                errors=draft.errors,
            )
        )

    invalid_count = sum(1 for row in rows if row.errors)
    duplicate_count = sum(1 for row in rows if not row.errors and row.duplicate)
    ready_count = sum(1 for row in rows if not row.errors and not row.duplicate)
    fallback_count = sum(
        1
        for row in rows
        if not row.errors
        and not row.duplicate
        and row.category_source == "fallback"
    )
    if invalid_count:
        warnings.append(
            f"{invalid_count} row(s) could not be parsed and will be skipped."
        )
    if duplicate_count:
        warnings.append(
            f"{duplicate_count} row(s) match transactions already recorded and "
            "will be skipped."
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
    )


def commit_import(db: Session, payload: ImportCommitRequest) -> ImportCommitResult:
    """Insert approved CSV rows in one transaction, skipping duplicates."""
    source = payload.source.strip() or IMPORT_SOURCE
    categories = _category_map(db)
    validated: List[Tuple[ImportCommitRow, Decimal, str]] = []
    for row in payload.rows:
        if row.category not in categories:
            raise ValueError(f"Line {row.line}: unknown category '{row.category}'")
        amount = money(parse_decimal(row.amount, field="amount"), field="amount")
        if amount == ZERO:
            raise ValueError(f"Line {row.line}: amount must not be zero")
        is_income = categories[row.category]
        if is_income and amount < ZERO:
            raise ValueError(
                f"Line {row.line}: income categories require a positive amount"
            )
        if not is_income and amount > ZERO:
            raise ValueError(
                f"Line {row.line}: payment categories require a negative amount"
            )
        row_hash = import_hash(payload.account, row.date, amount, row.description)
        validated.append((row, amount, row_hash))

    existing = _existing_hash_counts(db, [h for _, _, h in validated])
    seen: Counter[str] = Counter()
    skipped_lines: List[int] = []
    created: List[Transaction] = []
    note_text = (
        f"Imported from {payload.filename}" if payload.filename else "Imported from CSV"
    )
    # First pass: apply the multiset dedupe so we know which rows insert.
    insertable: List[Tuple[ImportCommitRow, Decimal, str]] = []
    for row, amount, row_hash in validated:
        if seen[row_hash] < existing.get(row_hash, 0):
            seen[row_hash] += 1
            skipped_lines.append(row.line)
            continue
        seen[row_hash] += 1
        insertable.append((row, amount, row_hash))
    # One batch groups every row this commit inserts so the history card can
    # list and revert the import as a unit. A fully-duplicate commit inserts
    # nothing and creates no batch.
    batch: Optional[ImportBatch] = None
    if insertable:
        batch = ImportBatch(
            source_kind="statement"
            if source == STATEMENT_IMPORT_SOURCE
            else "csv",
            filename=payload.filename,
            account=payload.account,
            source_label=source,
            transaction_count=len(insertable),
        )
        db.add(batch)
        db.flush()
    for row, amount, row_hash in insertable:
        transaction = Transaction(
            date=datetime.combine(row.date, time.min),
            description=row.description.strip(),
            amount=amount,
            category=row.category.strip(),
            subcategory=row.subcategory.strip(),
            is_child_support=(row.category.strip() == "Child Support"),
            source=source,
            notes=row.notes.strip() or note_text,
            import_hash=row_hash,
            import_batch_id=batch.id if batch is not None else None,
        )
        db.add(transaction)
        created.append(transaction)
    try:
        db.flush()
        transaction_ids = [transaction.id for transaction in created]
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


def revert_import_batch(db: Session, batch_id: int) -> int:
    """Delete one batch's transactions and stamp ``reverted_at``.

    Returns the number of transactions deleted. Only tracker transactions
    are touched (never ledger rows). Raises ``ValueError`` when the batch is
    missing or was already reverted.
    """
    batch = db.get(ImportBatch, batch_id)
    if batch is None:
        raise ValueError("Import batch not found")
    if batch.reverted_at is not None:
        raise ValueError("Import batch was already reverted")
    deleted = db.execute(
        select(Transaction).where(Transaction.import_batch_id == batch_id)
    ).scalars().all()
    count = 0
    for transaction in deleted:
        db.delete(transaction)
        count += 1
    batch.reverted_at = datetime.now(timezone.utc)
    db.commit()
    return count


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
    rule.updated_at = datetime.now(timezone.utc)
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
