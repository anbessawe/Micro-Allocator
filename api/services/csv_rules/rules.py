"""The category-resolution chain + the alias store + the merchant-rule
engine (§12.7zzz19).

MOVED from ``api/services/process_csv.py``: the bank-category alias
store (the KVState map), the deterministic resolution chain (alias →
bank label → squashed/mapped → token-subset → new proposal, the S2
transfer patterns, the §12.7c Refund sink, the merchant rules, the
sign fallback), the merchant-rule CRUD and the re-run engine. The
``process_csv`` module re-exports the public surface; the CSV parse
helpers (``_read_csv`` / ``_resolve_mapping`` / ``_row_amount``) stay
behind — the gate imports them lazily.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal
from typing import Dict, List, Literal, Mapping, Optional, Sequence, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from api import vocabulary
from api.models import FinancialCategory, KVState, MerchantRule, Transaction
from api.schemas import (
    MerchantRuleCreate,
    MerchantRuleUpdate,
    RerunRuleEngineResult,
)
from api.services import category_policy as policy_module


ZERO = Decimal("0.00")


#: ``FinancialCategory.name`` is capped at 80 characters; proposed new
#: category names are truncated to this limit.
CATEGORY_NAME_MAX_LENGTH = 80


def _collapse(text: str) -> str:
    return " ".join(text.strip().split())


#: KVState key holding the bank-category alias map: a JSON object mapping
#: alias keys (``category_alias_key`` slugs) to
#: ``{"bank_category": ..., "category": ...}`` records. No migration — the
#: same table the section settings persist through.
ALIASES_KEY = "bank_category_aliases"


class RuleConflictError(ValueError):
    """Raised when a merchant rule pattern already exists (case-insensitive)."""




# §12.7zzz5: the label-normalization family (``normalize_category_label`` /
# ``squash_label`` / ``category_alias_key`` + ``CATEGORY_STOPWORDS``) moved
# to :mod:`api.vocabulary` — the pure home. This module re-exports them so
# the category chain's call sites and the tests' imports stay valid.
normalize_category_label = vocabulary.normalize_category_label
squash_label = vocabulary.squash_label
category_alias_key = vocabulary.category_alias_key
CATEGORY_STOPWORDS = vocabulary.CATEGORY_STOPWORDS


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

