"""Step 5 — ONE label→account identity resolution (§12.7zzz spine).

The match chain the four implementations carried (``_match_preview_account``
+ ``_resolve_commit_account`` on the CSV side, ``_match_account_labels`` +
``_auto_create_account`` on the document side) collapses onto THIS module,
so both pipelines resolve an import label's account through one
deterministic chain:

1. :func:`match_account` — the EXISTING-account match (the numbered-label
   digit run → the institution/label equality → the type-style kind label →
   the institution+empty-number find).
2. :func:`resolve_account` — resolve-OR-CREATE over that match (the D11
   ``spec_from_label`` parser → reuse-or-create; ``None`` the escape hatch
   when the label carries no parsable spec).
3. :func:`match_labels` — the batch form the statement path's preview
   uses (one entry per label, aligned 1:1).

Pure of the pipeline's other stages — no category, no bucket, no pairing.
The accounts service is imported lazily (it imports ``process_csv`` at
module level for ``category_alias_key``; a top-level import here would
cycle).
"""

from __future__ import annotations

from typing import List, Optional, Sequence, Tuple

from sqlalchemy.orm import Session

from api.models import Account
from api.schemas import AccountCreate, AccountResponse
from api.vocabulary import ACCOUNT_KIND_KEYWORDS, KIND_LABELS  # §12.7zzz5: the pure home; re-exported.

#: The auto-create notes each path stamps on the account it creates.
CSV_IMPORT_NOTES = "Auto-created from an imported CSV/statement label."
STATEMENT_IMPORT_NOTES = "Auto-created from an imported statement label."

#: §12.7zf: product-name phrases whose presence in the statement's
#: ``account_type`` implies a kind even when the phrase carries no generic
#: keyword — BOA's "Adv Plus Banking" is a CHECKING product, and the
#: digits-only label ("3340 2895 5110") gives the deterministic parser no
#: keyword to work with. Checked before the generic keywords so a product
#: name can never be misread.
#:
#: §12.7zzz7: MOVED from ``process_doc._ACCOUNT_PRODUCT_KINDS`` — the
#: kind suggestion is the identity stage's second direction (label→kind,
#: next to label→account).
ACCOUNT_PRODUCT_KINDS: Tuple[Tuple[str, str], ...] = (
    ("adv plus banking", "checking"),
    ("advantage banking", "checking"),
    ("advantageplus banking", "checking"),
    ("interest checking", "checking"),
    ("premium banking", "checking"),
    ("relation banking", "checking"),
)


def suggest_kind(text: str) -> Optional[str]:
    """Map free-text product/type words to an account kind, or ``None``.

    §12.7zf's ``_classify_account_type`` moved here (§12.7zzz7): checks
    the product phrases first (:data:`ACCOUNT_PRODUCT_KINDS` — a product
    name wins over a generic keyword), then the generic keyword scan
    (:data:`api.vocabulary.ACCOUNT_KIND_KEYWORDS`, ordered most-specific
    first). Case-insensitive, fail-safe: ``None`` on empty text or no hit.
    """
    lowered = " ".join((text or "").lower().split())
    if not lowered:
        return None
    for phrase, kind in ACCOUNT_PRODUCT_KINDS:
        if phrase in lowered:
            return kind
    for keyword, kind in ACCOUNT_KIND_KEYWORDS:
        if keyword in lowered:
            return kind
    return None


def suggest_account_kinds(
    account_type: Optional[str], labels: Sequence[str]
) -> List[Optional[str]]:
    """§12.7zf: the suggested account kind per statement account label.

    Moved from ``process_doc._suggest_account_kinds`` (§12.7zzz7) — the
    identity stage now answers BOTH directions of a label's identity:
    label→account (:func:`match_labels`) and label→kind. The suggestion
    answers "what type of account is this?" when the deterministic label
    parser (``spec_from_label``) cannot: a digits-only BOA label carries
    no kind keyword, so the user had to pick "savings" manually. Two
    sources, in order:

    1. The statement's OWN product/type words (``account_type`` — e.g.
       "Adv Plus Banking", "EveryDay Checking", "Membership Savings").
       A product phrase in :data:`ACCOUNT_PRODUCT_KINDS` wins, else the
       first generic kind keyword hit ("checking"/"savings"/"credit"/
       "investment" …).
    2. The label itself (the same keyword scan the D11 parser runs) — a
       combined statement's per-row section headings ("Navy Federal
       Membership Savings - …") carry their own kind words.

    Returns one entry per label (aligned 1:1 with ``labels``); ``None``
    when neither source identifies a kind (the form keeps its default).
    Never raises.
    """
    from api.services import accounts as accounts_service

    product_hint = suggest_kind(account_type or "")
    results: List[Optional[str]] = []
    for label in labels:
        suggestion: Optional[str] = None
        if product_hint is not None:
            suggestion = product_hint
        else:
            parsed = accounts_service.spec_from_label(label)
            if parsed is not None and parsed.kind != "other":
                suggestion = parsed.kind
            else:
                label_hint = suggest_kind(label)
                if label_hint is not None:
                    suggestion = label_hint
        results.append(suggestion)
    return results


def collapse_label(value: str) -> str:
    """Collapse internal whitespace runs to single spaces and strip ends."""
    return " ".join(value.strip().split())


def _account_create_from_spec(spec: object, notes: str) -> AccountCreate:
    """Build the create-account payload from a parsed :class:`AccountSpec`.

    The spec's institution/kind/number/label become the account's identity;
    ``display_name`` carries through so the user's chosen name shows on
    transfers; ``notes`` marks how the account came to exist. The asset
    default is kind-aware (§12.7zm): a credit card / mortgage is money
    OWED, not cash on hand — a NON-asset account.
    """

    return AccountCreate(
        institution=spec.institution,
        kind=spec.kind,  # type: ignore[arg-type]
        account_number=spec.account_number,
        label=spec.label,
        display_name=spec.display_name,
        is_asset=spec.kind not in ("credit_card", "mortgage"),
        notes=notes,
    )


def match_account(
    db: Session, account_label: str
) -> Optional[AccountResponse]:
    """The existing account an import label matches (the match chain).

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
    normalized_label = collapse_label(label).lower()
    for account in accounts:
        if normalized_label in (
            collapse_label(account.institution).lower(),
            collapse_label(account.label).lower(),
        ):
            return AccountResponse.model_validate(account)
    kind = KIND_LABELS.get(normalized_label)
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


def account_identity_key(db: Session, account_label: str) -> str:
    """The STABLE hash key an import label names (§12.7zzz23 — the dedupe fix).

    The import dedupe hash keys its account component on the label's text,
    but the omlx extraction is NON-DETERMINISTIC: the same statement PDF
    re-imports under a different statement-level label per run (e.g.
    ``MICHAEL DAMTE HAILE - 3340 2895 5110`` vs ``... Adv Plus Banking -
    3340 2895 5110``). Keying the hash on the resolved account's STABLE
    identity instead makes a label flip that resolves to the SAME account
    hash identically — the re-import dedupes instead of re-importing the
    file's rows wholesale.

    Deterministic and fail-safe:

    1. A label carrying a 4+ digit number matches an existing account by
       that number (the D11 chain's strongest signal) → the key is
       ``acct:<id>`` — the account ROW's id, the most stable identity there
       is. Two labels of one account hash the same.
    2. Otherwise the label is the key's account component verbatim
       (whitespace-collapsed) — the escape hatch: an unresolvable label
       keys itself exactly as before, so nothing changes for a label the
       chain cannot place.

    The key is a hash INPUT only (its shape never leaves the hash); the
    account-id branch keeps the digitless-label collision out (two
    differently-worded digitless labels of one account would otherwise
    share a key).
    """
    from api.services import accounts as accounts_service

    label = account_label.strip()
    if not label:
        return ""
    digits = accounts_service.normalize_account_number(label)
    if len(digits) >= 4:
        for account in accounts_service.list_accounts(db):
            if (
                accounts_service.normalize_account_number(
                    account.account_number
                )
                == digits
            ):
                return f"acct:{account.id}"
    return collapse_label(label)


def match_labels(
    db: Session, labels: Sequence[str]
) -> List[Optional[AccountResponse]]:
    """The batch form of :func:`match_account` (one entry per label).

    The statement preview's S1 binding: each label matched by its 4+ digit
    number when it carries one, else by the whole label as the
    institution (the document path's historical two-step chain — the
    number match first, then the institution fallback). Unmatched labels
    map to ``None``. Never raises.
    """
    from api.services import accounts as accounts_service

    results: List[Optional[AccountResponse]] = []
    for label in labels:
        match: Optional[Account] = None
        digits = accounts_service.normalize_account_number(label)
        if len(digits) >= 4:
            for account in accounts_service.list_accounts(db):
                if accounts_service.normalize_account_number(
                    account.account_number
                ) == digits:
                    match = account
                    break
        if match is None:
            match = accounts_service.find_account(db, label, "")
        results.append(
            AccountResponse.model_validate(match) if match is not None else None
        )
    return results


def resolve_account(
    db: Session,
    label: str,
    *,
    notes: str = CSV_IMPORT_NOTES,
    warnings: Optional[List[str]] = None,
) -> Optional[Account]:
    """Resolve-OR-CREATE the account an import label names (D11).

    The MANDATORY binding both commit paths apply:

    1. :func:`match_account`'s existing match — a label the preview
       already matched never duplicates;
    2. ``spec_from_label`` → reuse-or-create (the D11 parser's
       institution/kind/number; ``kind`` defaults to ``"other"`` — the
       escape hatch for a label the parser cannot place);
    3. ``None`` — the label carries no parsable spec at all (the rows stay
       unbound for the Banking-settings backfill).

    Returns the ORM :class:`Account` (or ``None`` when unresolvable);
    creation failures degrade to ``None`` and append one ``warnings``
    entry (a bad label never fails the whole commit). When a NEW account
    was created, ``warnings`` also receives the
    ``"Auto-created account '<label>'"`` wording — the callers'
    confirmation panel reports it (a REUSED account never warns).
    """
    from api.services import accounts as accounts_service

    matched = match_account(db, label)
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
        account = accounts_service.create_account(
            db, _account_create_from_spec(spec, notes)
        )
    except ValueError as exc:
        if warnings is not None:
            warnings.append(
                f"Auto-create failed for '{label}': {exc} — its rows stay "
                f"unbound; create the account in Banking settings."
            )
        return None
    if warnings is not None:
        warnings.append(f"Auto-created account '{label}'.")
    return account
