"""The AI-proposes-a-category-and-rule approval flow (§12.7zzz19).

MOVED from ``api/services/process_csv.py``: the unruled-family
grouping (the CSV re-parse + the shared row-based grouping), the
category gate call (the omlx gate — lazily imported, this module
stays LLM-free on import), the deterministic validation chain and
the accept path (the idempotent category create + the rule seed +
the per-rule re-run). The CSV parse helpers stay behind in
``process_csv`` and are imported lazily (the gate→process_csv cycle
would otherwise close; the codebase's established pattern).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from api.models import FinancialCategory, MerchantRule
from api.schemas import (
    AiCategorySuggestion,
    AiCategorySuggestionRequest,
    AiCategorySuggestionResponse,
    CategoryCreate,
    CategorySuggestionAcceptRequest,
    CategorySuggestionAcceptResult,
    MerchantRuleCreate,
    MerchantRuleResponse,
)
from api.services.csv_rules.rules import (
    ZERO,
    _category_map,
    _collapse,
    _normalize_pattern,
    _rule_pattern_taken,
    _sign_agnostic_names,
    _suggest_category,
    _transfer_categories,
    _validate_rule_category,
    create_rule,
    get_category_aliases,
    rerun_rule_engine,
)
from api.pipeline import identity as pipeline_identity


#: The catchall categories the re-run engine re-tags out of (the same set
#: :func:`rerun_rule_engine` uses — duplicated here because the accept path
#: counts its own re-run delta; keep the two in sync).
_ACCEPT_CATCHALLS = frozenset({"Other Expenses", "Uncategorized"})

#: Up to this many example descriptions per proposed family (the gate's
#: context stays small; the UI shows the same count).
_MAX_SUGGESTION_EXAMPLES = 3


def _collapse_label(value: str) -> str:
    """Collapse internal whitespace runs to single spaces and strip ends."""
    return pipeline_identity.collapse_label(value)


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
    from api.services.process_csv import _read_csv, _resolve_mapping

    headers, raw_rows = _read_csv(payload.csv_text)
    mapping = _resolve_mapping(headers, payload.mapping)
    rows: List[Tuple[Optional[date], str, Decimal, str]] = []
    for _line, values in raw_rows:
        from api.services.process_csv import _parse_date

        day = _parse_date(values.get(mapping["date"] or "", ""))
        description = _collapse(values.get(mapping["description"] or "", ""))
        if day is None or not description:
            continue
        from api.services.process_csv import _row_amount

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
        from api.services.process_csv import _parse_date, _parse_amount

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
