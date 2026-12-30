"""The main pipeline: extraction, preview, commit, lists and deletes.

§12.7zzz12: MOVED from ``api/services/process_doc.py`` — the LLM
extraction + edited-fields validation, the preview build, the
duplicate check, ``commit_document``'s dispatch, the list/delete
entry points and the account-identity matching helpers. The
family specifics (the mortgage commit, the bank commit) live in
``mortgage.py`` / ``bank.py``.
"""

from __future__ import annotations


import base64
import binascii
import hashlib
import logging
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from api.config import get_settings
from api.models import (
    DocumentImport,
    ImportBatch,
    MortgageStatement,
    TaxDocument,
)
from api.pipeline import identity as pipeline_identity
from api.pipeline import pair as pipeline_pair
from api.schemas import (
    AccountResponse,
    CommittedAccountLabel,
    DocumentCommitRequest,
    DocumentCommitResult,
    DocumentDuplicateInfo,
    DocumentPreview,
    ImportPreviewRequest,
    MortgageSuggestionResponse,
)
from api.services import process_csv as process_csv_service
from api.services.documents.bank import (
    _bank_account_groups,
    _bank_bridge_csv,
    _coerce_bank,
    _commit_bank,
    bank_prompt,
    bank_warnings,
)
from api.services.documents.mortgage import (
    _coerce_mortgage,
    _commit_mortgage,
    mortgage_prompt,
    mortgage_schedule_suggestion,
    mortgage_warnings,
)
from api.services.documents.parsing import (
    DOCUMENT_KINDS,
    MAX_TEXT_CHARS,
    _OCR_LOW_CONFIDENCE_THRESHOLD,
    _OCR_LOW_CONFIDENCE_WARNING_CAP,
    _prefer_numbered_label,
    llm_host_is_local,
    prepare_document_text,
    sniff_pdf,
    strip_boilerplate,
    suggest_account_label,
)
from api.services.documents.reconcile import (
    _coerce_tax1099,
    _coerce_w2,
    _reconcile_and_validate,
    tax1099_prompt,
    tax1099_warnings,
    w2_prompt,
    w2_warnings,
)
from api.services.documents.schemas import (
    BankStatementFields,
    DocumentPreviewError,
    EditedFieldsError,
    LoanFields,
    Tax1099Fields,
    W2Fields,
)
from api.services.documents.tax import (
    _tax1099_commit_warnings,
    _upsert_tax_document,
    _upsert_w2_tax_document,
)

logger = logging.getLogger(__name__)

#: Per-kind fields model, used to validate client-edited commit fields.
_KIND_FIELDS_MODELS: Dict[str, type] = {
    "w2": W2Fields,
    "tax_1099": Tax1099Fields,
    "mortgage": LoanFields,
    "bank_statement": BankStatementFields,
}
@dataclass
class _PreviewLegRow:
    """The preview re-pair pass's :class:`derive.LegRow` adapter (§12.7zxh).

    ``_fields_payload``'s statement-level cross-account pass needs
    ``derive.stamp_pairs``' row shape (``leg`` / ``leg_seeded`` /
    ``category``) while writing the stamps back onto the ``rows_status``
    dicts; this mutable adapter is the bridge. The row's leg is the
    BRIDGE-STAMPED leg (the group plan's output) with the user's seeded
    override winning; ``leg_seeded`` marks the user's override so
    ``stamp_pairs`` keeps its direction. The partner line is written by
    the stage's ``stamp_cross_account`` core (§12.7zzz slice 4) and
    copied back onto the status dict by the caller.
    """

    leg: Optional[str]
    leg_seeded: bool
    category: Optional[str]
    leg_partner_line: Optional[int] = None


def _fields_payload(
    db: Session, kind: str, fields_model: BaseModel
) -> Dict[str, Any]:
    """Serialize a coerced model to JSON-safe values (Decimals as strings).

    For ``bank_statement`` the payload additionally carries a ``rows_status``
    list aligned 1:1 with ``fields.rows``: the per-row ``duplicate`` flag and
    ``errors`` list computed by the *same* :func:`process_csv_service.preview_import`
    bridge that ``_commit_bank`` runs at commit time (without committing), so
    the preview grid can show duplicate/error status before the commit. Rows
    are bridged per effective account (a combined multi-account statement
    hashes each row against its own account), and each status is written back
    at the row's own index. When a bridge run's output is not the same length
    as its row group, those rows degrade to empty status (fail-safe, never a
    wrong alignment).
    """
    payload = fields_model.model_dump(mode="json")
    if kind == "bank_statement" and isinstance(payload.get("rows"), list):
        rows_count = len(payload["rows"])
        empty_status = {
            "duplicate": False,
            "errors": [],
            # §12.7zw-next: the bridge's DERIVED category + its source
            # (the preview grid shows the suggestion — e.g. "Rent" with an
            # amber "Suggested" marker — instead of an empty placeholder).
            "category": None,
            "category_source": None,
            # §12.7zs: the derive stage's per-row tags (the preview grid
            # shows the derived bucket + transfer leg before commit).
            "bucket": None,
            "leg": None,
            "leg_partner_line": None,
            # §12.7zu: the derive stage's source match (the preview grid
            # shows the derived source before commit).
            "source_id": None,
            # §12.7zzz: the STAGED table's per-cell flag map (the preview
            # grid renders the fix prompts — "Unbound — pick or create an
            # account", "No category — pick one", …).
            "flags": {},
        }
        statuses: List[Dict[str, Any]] = [
            dict(empty_status) for _ in range(rows_count)
        ]
        try:
            assert isinstance(fields_model, BankStatementFields)
            transfer_names = process_csv_service._transfer_categories(db)
            # §12.7zxh: the cross-account REPAIR at the PREVIEW stage — the
            # per-group bridges below pair greedily WITHIN each account, so
            # a combined statement's money move (the savings outflow ↔ the
            # checking inflow) would never form at preview time even though
            # the Processing/commit stages pair it. Collect every group's
            # transfer legs and re-pair the multi-member
            # ``(date, abs(amount))`` keys statement-wide, mirroring
            # ``process_bank``'s dry-run pass exactly (the partner line is
            # the statement-level line: row 0 → line 2).
            # §12.7zxi: the leg collection gates on the row's EFFECTIVE
            # category — the user's review override
            # (``fields_model.rows[index].category``) when set, else the
            # BRIDGE-DERIVED one. The PROCESS stage
            # (``category=preview_row.category or "Other Expenses"``) and
            # the COMMIT's bridge (``_bank_bridge_csv``) both carry the
            # row's own category, so a row the user re-categorised to a
            # non-transfer category must exit the pairing at preview too
            # (a "Utilities" override on a transfer-keyed row no longer
            # shows a stale transfer leg). The status dicts keep shipping
            # the DERIVED category + ``category_source`` (the grid renders
            # the override itself); only the membership decision changes.
            # One entry per transfer-category leg: (status dict, parsed
            # amount, statement row index, group account label).
            legs: List[Tuple[Dict[str, Any], Decimal, int, str]] = []
            for account, group in _bank_account_groups(fields_model):
                group_rows = [row for _index, row in group]
                bridge = process_csv_service.preview_import(
                    db,
                    ImportPreviewRequest(
                        csv_text=_bank_bridge_csv(group_rows), account=account
                    ),
                )
                if len(bridge.rows) != len(group_rows):
                    continue
                for (index, row), bridged in zip(group, bridge.rows):
                    statuses[index] = {
                        "duplicate": bool(bridged.duplicate),
                        "errors": list(bridged.errors),
                        # §12.7zw-next: the derived category + its source
                        # ride the status so the preview shows the
                        # suggestion (a placeholder "— suggested —" hid the
                        # derived value the grid was already computing).
                        "category": bridged.category,
                        "category_source": bridged.category_source,
                        "bucket": bridged.bucket,
                        "leg": bridged.leg,
                        "leg_partner_line": bridged.leg_partner_line,
                        "source_id": bridged.source_id,
                        # §12.7zzz: the staged table's per-cell flag map
                        # rides the bridge status (the preview grid renders
                        # the fix prompts — the same map the CSV preview
                        # carries on its rows).
                        "flags": dict(bridged.flags),
                        # Private re-pair key (consumed below; NOT part of
                        # the status dict the payload ships — deleted
                        # before writeback so the grid stays unchanged).
                        "_date": bridged.date,
                    }
                    # §12.7zxi: the pairing membership uses the row's
                    # EFFECTIVE category — the review override (the row's
                    # own ``category`` field) wins; "" means no override,
                    # so the bridge-derived category applies. The PROCESS
                    # stage (``preview_row.category or "Other Expenses"``)
                    # and the COMMIT's bridge (``_bank_bridge_csv``) both
                    # carry the row's own category, so a row the user
                    # re-categorised to a non-transfer category must exit
                    # the pairing at preview too — otherwise the grid shows
                    # a stale transfer leg that Processing/commit drop.
                    # The status dicts keep shipping the DERIVED category +
                    # ``category_source`` (the grid renders the override
                    # itself); only the membership decision changes.
                    effective_category = row.category.strip() or bridged.category
                    if (
                        effective_category in transfer_names
                        and not bridged.errors
                        and not bridged.duplicate
                    ):
                        # The re-pair rides the COMMIT's fresh-legs-only
                        # contract: a duplicate row is skipped by the commit
                        # (its counterpart already carries the pair), so its
                        # leg never rides the pairing.
                        amount = process_csv_service._parse_amount(bridged.amount)
                        if amount is not None:
                            legs.append((statuses[index], amount, index, account))
            # The user's per-row leg override (the row-end Edit dialog)
            # seeds the leg BEFORE any pairing — the explicit leg wins the
            # direction (the §12.7zr contract); an unset one is None.
            seeded_legs: Dict[int, Optional[str]] = {
                index: row.leg for index, row in enumerate(fields_model.rows)
            }
            grouped: Dict[
                Tuple[str, Decimal],
                List[Tuple[Dict[str, Any], Decimal, int, str]],
            ] = {}
            for status, amount, index, identity in legs:
                grouped.setdefault((status["_date"], abs(amount)), []).append(
                    (status, amount, index, identity)
                )
            for members in grouped.values():
                if len(members) < 2:
                    continue
                # §12.7zzz slice 4: the plan→stamp core lives in the
                # pairing stage (``pipeline_pair.stamp_cross_account``)
                # — shared with ``process_bank``'s dry-run pass so the
                # two can never drift. The adapter keeps the stamps
                # flowing back onto the status dicts (the row's leg IS
                # the user's seeded override when one exists; the
                # unseeded member takes the neutral reset below).
                row_list: List[_PreviewLegRow] = [
                    _PreviewLegRow(
                        leg=seeded_legs.get(index) or status["leg"],
                        leg_seeded=seeded_legs.get(index) is not None,
                        category=status["category"],
                        leg_partner_line=status["leg_partner_line"],
                    )
                    for status, _amount, index, _identity in members
                ]
                pairs = pipeline_pair.stamp_cross_account(
                    row_list,
                    members,
                    transfer_names,
                    amount_of=lambda member: member[1],
                    identity_of=lambda member: member[3],
                    line_of=lambda member: member[2] + 2,
                )
                for row, (status, _amount, _index, _identity) in zip(
                    row_list, members
                ):
                    status["leg"] = row.leg
                    status["leg_partner_line"] = row.leg_partner_line
                del pairs
            # Drop the private re-pair key so the status dicts ship exactly
            # the shape the grid pins.
            for status in statuses:
                status.pop("_date", None)
        except Exception as exc:
            logger.warning(
                "Bank rows_status bridge failed: %s", exc, exc_info=True
            )
            statuses = [dict(empty_status) for _ in range(rows_count)]
        payload["rows_status"] = statuses
    return payload


# ---------------------------------------------------------------------------
# Main pipeline
# ---------------------------------------------------------------------------


def _extract_fields(
    kind: str, text: str
) -> Tuple[BaseModel, List[str], str]:
    """Run the LLM extraction for one kind and coerce/reconcile the output.

    §12.7zxg: the extraction's context is the boilerplate-STRIPPED text
    (:func:`strip_boilerplate`) — the voucher/marketing/contact/barcode
    chrome is dropped so the LLM sees data lines only (the preview + the
    fingerprint keep the raw text). The strip is fail-safe: a page that
    strips to nothing keeps its original text.

    Returns ``(model, warnings, stripped_text)`` — §12.7zzz22 (slice 22):
    the third element is exactly the context the extraction saw (one page
    per blank-line block), which the preview ships as the read-only echo
    under the edit form.
    """
    from ai import extract as ai_extract  # lazy: keeps this module LLM-free on import

    prompts: Dict[str, Any] = {
        "w2": (w2_prompt(), W2Fields),
        "tax_1099": (tax1099_prompt(), Tax1099Fields),
        "mortgage": (mortgage_prompt(), LoanFields),
        "bank_statement": (bank_prompt(), BankStatementFields),
    }
    prompt, schema_model = prompts[kind]
    settings = get_settings()
    stripped_text = "\n\n".join(strip_boilerplate(text.split("\n\n")))
    result = ai_extract.extract_structured(
        prompt,
        schema_model,
        context=stripped_text[:MAX_TEXT_CHARS],
        model=settings.llm_model,
        timeout=settings.llm_timeout,
        reconcile=_reconcile_and_validate,
    )
    if result.error is not None or result.value is None:
        raise DocumentPreviewError(f"Extraction failed: {result.error}")
    model = result.value
    shape_repairs = [
        f"Shape repair: {repair}." for repair in result.repairs
    ]
    if kind == "w2":
        assert isinstance(model, W2Fields)
        coerced = _coerce_w2(model)
        return coerced, shape_repairs + w2_warnings(coerced), stripped_text
    if kind == "tax_1099":
        assert isinstance(model, Tax1099Fields)
        coerced = _coerce_tax1099(model)
        return coerced, shape_repairs + tax1099_warnings(coerced), stripped_text
    if kind == "mortgage":
        assert isinstance(model, LoanFields)
        coerced = _coerce_mortgage(model)
        warnings = shape_repairs + mortgage_warnings(coerced)
        if model.statement_date is not None and coerced.statement_date is None:
            warnings.insert(
                0,
                f"Statement date '{model.statement_date.strip()}' could not be "
                "parsed; it was cleared.",
            )
        return coerced, warnings, stripped_text
    assert isinstance(model, BankStatementFields)
    coerced = _coerce_bank(model)
    return coerced, shape_repairs + bank_warnings(coerced), stripped_text


def _validate_edited_fields(
    kind: str, payload: Dict[str, Any]
) -> Tuple[BaseModel, List[str]]:
    """Validate the client's full fields object and run the same
    coerce/warnings chain the LLM path uses.

    The payload must carry every key of the kind's fields model (the
    preview emits exactly those); missing keys or values that fail the
    model's validation raise :class:`EditedFieldsError` (HTTP 422). The
    mortgage statement-date repair (unparseable → cleared + warning)
    applies here too, mirroring :func:`_extract_fields`.
    """
    model_class = _KIND_FIELDS_MODELS[kind]
    try:
        model = model_class.model_validate(payload)
    except Exception as exc:
        raise EditedFieldsError(f"Invalid edited fields: {exc}") from exc
    if kind == "w2":
        assert isinstance(model, W2Fields)
        coerced = _coerce_w2(model)
        return coerced, w2_warnings(coerced)
    if kind == "tax_1099":
        assert isinstance(model, Tax1099Fields)
        coerced = _coerce_tax1099(model)
        return coerced, tax1099_warnings(coerced)
    if kind == "mortgage":
        assert isinstance(model, LoanFields)
        coerced = _coerce_mortgage(model)
        warnings = mortgage_warnings(coerced)
        if model.statement_date is not None and coerced.statement_date is None:
            warnings.insert(
                0,
                f"Statement date '{model.statement_date.strip()}' could not be "
                "parsed; it was cleared.",
            )
        return coerced, warnings
    assert isinstance(model, BankStatementFields)
    coerced = _coerce_bank(model)
    return coerced, bank_warnings(coerced)


def _build_preview(
    db: Session,
    *,
    filename: str,
    content_type: str,
    raw: bytes,
    provided_text: Optional[str],
    kind: Optional[str],
) -> Tuple[DocumentPreview, str]:
    """Run the full preview pipeline; return (preview, source fingerprint)."""
    page_texts, source, ocr_confidences = prepare_document_text(
        filename=filename, content_type=content_type, raw=raw, provided_text=provided_text
    )
    if source == "pdf-no-text-layer":
        raise DocumentPreviewError(
            "No text layer found and OCR produced no text — export the PDF "
            "as text or paste the statement text."
        )
    joined = "\n\n".join(page_texts)
    if len(joined) > MAX_TEXT_CHARS:
        raise DocumentPreviewError(
            f"Document text exceeds the {MAX_TEXT_CHARS} character limit"
        )
    resolved_kind = kind if kind is not None else sniff_pdf(joined)
    if resolved_kind not in DOCUMENT_KINDS:
        raise DocumentPreviewError(f"Unknown document kind: {resolved_kind}")

    fingerprint = (
        hashlib.sha256(raw).hexdigest()
        if raw
        else hashlib.sha256(joined.encode("utf-8")).hexdigest()
    )
    warnings: List[str] = []
    ocr_confidence: Optional[float] = None
    if source == "pdf-ocr":
        warnings.append(
            "OCR'd from a scanned PDF — verify the extracted text against "
            "the original."
        )
        known = [value for value in ocr_confidences if value is not None]
        if known:
            ocr_confidence = min(known)
        # One warning per low-confidence page (tesseract 0-100 scale), capped
        # at the first 3 so a badly scanned document does not flood the list.
        low_flagged = 0
        for index, value in enumerate(ocr_confidences):
            if value is None or low_flagged >= 3:
                continue
            if value < _OCR_LOW_CONFIDENCE_THRESHOLD:
                low_flagged += 1
                warnings.append(
                    f"Low OCR confidence (page {index + 1}: "
                    f"{value:.1f}%) — verify the extracted text."
                )
    if not llm_host_is_local():
        warnings.append(
            "LLM_HOST is not local — document text was sent to a remote "
            "endpoint."
        )
    existing = db.scalars(
        select(DocumentImport).where(DocumentImport.source_sha256 == fingerprint)
    ).first()
    duplicate = existing is not None
    if existing is not None:
        warnings.append(
            f"This document matches previously imported file "
            f"'{existing.filename}'."
        )

    fields_model, field_warnings, stripped_text = _extract_fields(
        resolved_kind, joined
    )
    warnings.extend(field_warnings)

    # §12.2: a blank extracted bank account gets the deterministic
    # fallback label (account-number line > keyword line > filename stem)
    # BEFORE the fields payload is built, so the bridge/duplicate status
    # runs the same account the commit will. A digitless extraction (the
    # LLM returning the cardholder name) is upgraded to the statement's
    # account-number line when one exists — the numbered label is what
    # matches an existing account (D11). The §11.5a edited-fields
    # commit path never reaches this — a client-supplied account stays
    # verbatim there.
    if resolved_kind == "bank_statement" and isinstance(
        fields_model, BankStatementFields
    ):
        if not fields_model.account.strip():
            fields_model = fields_model.model_copy(
                update={
                    "account": suggest_account_label(filename, joined),
                }
            )
        else:
            upgraded = _prefer_numbered_label(
                fields_model.account, filename, joined
            )
            if upgraded != fields_model.account:
                fields_model = fields_model.model_copy(update={"account": upgraded})
        account_labels = [
            account for account, _group in _bank_account_groups(fields_model)
        ]
        account_matches = _match_account_labels(db, account_labels)
        suggested_kinds = _suggest_account_kinds(fields_model, account_labels)
    else:
        account_labels = []
        account_matches = []
        suggested_kinds = []

    preview = DocumentPreview(
        kind=resolved_kind,  # type: ignore[arg-type]
        filename=filename,
        source=source,  # type: ignore[arg-type]
        page_count=len(page_texts),
        duplicate=duplicate,
        duplicate_of=existing.filename if existing is not None else None,
        warnings=warnings,
        fields=_fields_payload(db, resolved_kind, fields_model),
        ocr_confidence=ocr_confidence,
        account_labels=account_labels,
        account_matches=account_matches,
        suggested_kinds=suggested_kinds,
        stripped_text=stripped_text,
    )
    return preview, fingerprint


def _match_account_labels(
    db: Session, labels: List[str]
) -> List[Optional[AccountResponse]]:
    """Match statement account labels to existing accounts rows (S1/D11).

    §12.7zzz: delegates to the pipeline's identity stage
    (:func:`api.pipeline.identity.match_labels`) — the batch form of the
    label→account chain has ONE home shared with the CSV path's preview
    match. Deterministic, fail-safe: each label is matched by normalized
    ``(institution, account_number)`` when the label carries a 4+ digit
    number, else by the whole label as the institution. The first match
    wins; unmatched labels map to ``None`` (the user creates/chooses the
    account in the review UI). Never raises.
    """
    return pipeline_identity.match_labels(db, labels)


def match_label(db: Session, label: str) -> Optional[AccountResponse]:
    """§12.7zzz22 (slice 22): re-resolve ONE (possibly edited) account
    label to its existing-account match — the no-LLM answer behind
    ``POST /api/documents/match-label``.

    Delegates to the same single-label chain the preview's batch match
    runs (:func:`api.pipeline.identity.match_account`), so an edited label
    in review re-resolves exactly like an extracted one would — the
    deterministic chain has ONE home. ``None`` when nothing matches (the
    user creates/chooses the account; the commit never fails on it).
    """
    return pipeline_identity.match_account(db, label)


#: §12.7zf: product-name phrases whose presence in the statement's
#: ``account_type`` implies a kind even when the phrase carries no generic
#: keyword — BOA's "Adv Plus Banking" is a CHECKING product, and the
#: digits-only label ("3340 2895 5110") gives the deterministic parser no
#: keyword to work with. Checked before the generic keywords so a product
#: name can never be misread.
_ACCOUNT_PRODUCT_KINDS: Tuple[Tuple[str, str], ...] = (
    ("adv plus banking", "checking"),
    ("advantage banking", "checking"),
    ("advantageplus banking", "checking"),
    ("interest checking", "checking"),
    ("premium banking", "checking"),
    ("relation banking", "checking"),
)


def _suggest_account_kinds(
    fields_model: BankStatementFields, labels: List[str]
) -> List[Optional[str]]:
    """§12.7zf: the suggested account kind per statement account label.

    §12.7zzz7: delegates to the pipeline's identity stage
    (:func:`api.pipeline.identity.suggest_account_kinds`) — the stage
    answers BOTH directions of a label's identity (label→account via
    :func:`match_labels`, label→kind via this). The suggestion answers
    "what type of account is this?" when the deterministic label parser
    (``spec_from_label``) cannot: a digits-only BOA label carries no kind
    keyword, so the user had to pick "savings" manually. Two sources, in
    order:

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
    return pipeline_identity.suggest_account_kinds(
        fields_model.account_type, labels
    )


def _classify_account_type(text: str) -> Optional[str]:
    """Map free-text product/type words to an account kind, or None.

    §12.7zzz7: delegates to the pipeline's identity stage
    (:func:`api.pipeline.identity.suggest_kind`) — the product phrases
    first (``adv plus banking`` → checking), then the generic keyword
    scan (the vocabulary's keyword list, ordered most-specific first).
    Case-insensitive, fail-safe.
    """
    return pipeline_identity.suggest_kind(text)


#: §12.7zf: product-name phrases whose presence in the statement's
#: ``account_type`` implies a kind even when the phrase carries no generic
#: keyword — BOA's "Adv Plus Banking" is a CHECKING product, and the
#: digits-only label ("3340 2895 5110") gives the deterministic parser no
#: keyword to work with. Checked before the generic keywords so a product
#: name can never be misread.
#:
#: §12.7zzz7: MOVED to ``api.pipeline.identity.ACCOUNT_PRODUCT_KINDS`` —
#: this name stays as the re-export (the identity stage owns the chain).
_ACCOUNT_PRODUCT_KINDS: Tuple[Tuple[str, str], ...] = (
    pipeline_identity.ACCOUNT_PRODUCT_KINDS
)

def preview_document(
    db: Session,
    *,
    filename: str,
    content_type: str,
    raw: bytes,
    provided_text: Optional[str],
    kind: Optional[str],
) -> DocumentPreview:
    """Build the review preview for one document upload (no DB writes)."""
    preview, _ = _build_preview(
        db,
        filename=filename,
        content_type=content_type,
        raw=raw,
        provided_text=provided_text,
        kind=kind,
    )
    return preview


def decode_raw_base64(value: Optional[str]) -> bytes:
    """Decode an optional base64 upload into raw bytes (400-mapped errors)."""
    if not value:
        return b""
    try:
        return base64.b64decode(value, validate=True)
    except binascii.Error as exc:
        raise ValueError("raw_base64 is not valid base64") from exc


def duplicate_check(
    db: Session,
    *,
    filename: str,
    content_type: str,
    raw: bytes,
    provided_text: Optional[str],
    kind: Optional[str],
) -> DocumentDuplicateInfo:
    """§12.7zxc: the fingerprint-only duplicate check (NO LLM extraction).

    Prepares the document text (PDF parse / OCR / pasted text — the same
    chain the preview runs), computes the sha256 fingerprint and matches it
    against the committed audit rows. Returns the sniffed kind, the page
    count and the duplicate answer so the UI can ask "extract anyway?"
    BEFORE the expensive extraction fires; a "keep" answer re-runs the
    normal :func:`preview_document` (extraction included).
    """
    page_texts, _source, _ocr_confidences = prepare_document_text(
        filename=filename, content_type=content_type, raw=raw, provided_text=provided_text
    )
    joined = "\n\n".join(page_texts)
    resolved_kind = kind if kind is not None else sniff_pdf(joined)
    fingerprint = (
        hashlib.sha256(raw).hexdigest()
        if raw
        else hashlib.sha256(joined.encode("utf-8")).hexdigest()
    )
    existing = db.scalars(
        select(DocumentImport).where(DocumentImport.source_sha256 == fingerprint)
    ).first()
    return DocumentDuplicateInfo(
        kind=resolved_kind if resolved_kind in DOCUMENT_KINDS else "",
        fingerprint=fingerprint,
        page_count=len(page_texts),
        duplicate=existing is not None,
        duplicate_of=existing.filename if existing is not None else None,
    )


def commit_document(
    db: Session, payload: DocumentCommitRequest
) -> DocumentCommitResult:
    """Re-validate and persist one confirmed document upload.

    When ``payload.fields`` is provided (the §11.5a edited-fields path) the
    LLM extraction is skipped: the client's full fields object is validated
    against the kind's model and put through the same coerce/warnings chain
    the preview uses. Everything else — text preparation, fingerprint,
    duplicate check, OCR/remote-LLM warnings, the bank rows_status bridge and
    the 1099-DIV ledger cross-check — runs identically on both paths.
    """
    raw = decode_raw_base64(payload.raw_base64)
    page_texts, source, ocr_confidences = prepare_document_text(
        filename=payload.filename,
        content_type=payload.content_type,
        raw=raw,
        provided_text=payload.text,
    )
    joined = "\n\n".join(page_texts)
    if len(joined) > MAX_TEXT_CHARS:
        raise DocumentPreviewError(
            f"Document text exceeds the {MAX_TEXT_CHARS} character limit"
        )
    fingerprint = (
        hashlib.sha256(raw).hexdigest()
        if raw
        else hashlib.sha256(joined.encode("utf-8")).hexdigest()
    )

    warnings: List[str] = []
    if source == "pdf-ocr":
        warnings.append(
            "OCR'd from a scanned PDF — verify the extracted text against "
            "the original."
        )
        low_flagged = 0
        for index, value in enumerate(ocr_confidences):
            if value is None or low_flagged >= _OCR_LOW_CONFIDENCE_WARNING_CAP:
                continue
            if value < _OCR_LOW_CONFIDENCE_THRESHOLD:
                low_flagged += 1
                warnings.append(
                    f"Low OCR confidence (page {index + 1}: "
                    f"{value:.1f}%) — verify the extracted text."
                )
    if not llm_host_is_local():
        warnings.append(
            "LLM_HOST is not local — document text was sent to a remote "
            "endpoint."
        )
    existing = db.scalars(
        select(DocumentImport).where(DocumentImport.source_sha256 == fingerprint)
    ).first()
    if existing is not None:
        warnings.append(
            f"This document matches previously imported file "
            f"'{existing.filename}'."
        )

    if payload.fields is not None:
        fields_model, field_warnings = _validate_edited_fields(
            payload.kind, payload.fields
        )
    else:
        fields_model, field_warnings, _stripped_text = _extract_fields(
            payload.kind, joined
        )
        # The re-extract path upgrades a digitless bank account to the
        # statement's account-number line, exactly like the preview does —
        # an edited-fields commit keeps the client's account verbatim.
        if payload.kind == "bank_statement" and isinstance(
            fields_model, BankStatementFields
        ):
            if not fields_model.account.strip():
                fields_model = fields_model.model_copy(
                    update={
                        "account": suggest_account_label(
                            payload.filename, joined
                        ),
                    }
                )
            else:
                upgraded = _prefer_numbered_label(
                    fields_model.account, payload.filename, joined
                )
                if upgraded != fields_model.account:
                    fields_model = fields_model.model_copy(
                        update={"account": upgraded}
                    )
    warnings.extend(field_warnings)

    kind = payload.kind
    document_id: Optional[int] = None
    imported = 0
    skipped_duplicates = 0
    batch_ids: List[int] = []
    bound_accounts: List[CommittedAccountLabel] = []
    schedule_suggestion: Optional[MortgageSuggestionResponse] = None

    if kind == "w2":
        assert isinstance(fields_model, W2Fields)
        document_id = _upsert_w2_tax_document(db, fields_model, fingerprint)
    elif kind == "tax_1099":
        assert isinstance(fields_model, Tax1099Fields)
        document_id = _upsert_tax_document(db, fields_model, fingerprint)
        warnings.extend(_tax1099_commit_warnings(db, fields_model))
    elif kind == "mortgage":
        assert isinstance(fields_model, LoanFields)
        statement_id = _commit_mortgage(db, fields_model, fingerprint)
        document_id = statement_id
        # The schedule-seed offer (§12.7f follow-up): the commit response
        # carries the suggestion so the confirmation panel can offer
        # "seed the monthly schedule" in one step — no second navigation.
        statement = db.get(MortgageStatement, statement_id)
        if statement is not None:
            suggestion = mortgage_schedule_suggestion(db, statement)
            if suggestion is not None:
                schedule_suggestion = MortgageSuggestionResponse(
                    kind=suggestion["kind"],  # type: ignore[arg-type]
                    description=str(suggestion["description"]),
                    category=str(suggestion["category"]),
                    amount=suggestion["amount"],  # type: ignore[arg-type]
                    start_date=suggestion["start_date"],  # type: ignore[arg-type]
                    duration_months=int(suggestion["duration_months"]),  # type: ignore[arg-type]
                    cadence=str(suggestion["cadence"]),
                    notes=str(suggestion["notes"]),
                )
    else:
        assert isinstance(fields_model, BankStatementFields)
        if fields_model.rows:
            (
                imported,
                skipped_duplicates,
                batch_ids,
                bound_accounts,
            ) = _commit_bank(
                db,
                fields_model,
                payload.filename,
                warnings,
                payload.account_ids,
                payload.account_specs,
            )
        else:
            warnings.append("No transaction rows were found in the statement.")

    audit = DocumentImport(
        filename=payload.filename,
        source_sha256=fingerprint,
        kind=kind,
        status="committed",
        warnings="\n".join(warnings),
    )
    db.add(audit)
    db.flush()
    # §12.7zh: stamp every batch this commit created with the audit row's
    # id — the join key the consolidated history table renders on.
    for batch_id in batch_ids:
        batch = db.get(ImportBatch, batch_id)
        if batch is not None:
            batch.document_import_id = audit.id
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise
    return DocumentCommitResult(
        status="committed",
        document_id=document_id,
        audit_id=audit.id,
        imported=imported,
        skipped_duplicates=skipped_duplicates,
        batch_id=batch_ids[0] if batch_ids else None,
        batch_ids=batch_ids,
        bound_accounts=bound_accounts,
        schedule_suggestion=schedule_suggestion,
        warnings=warnings,
    )

def list_documents(db: Session) -> List[DocumentImport]:
    """Audit/history rows, newest first."""
    stmt = select(DocumentImport).order_by(
        DocumentImport.created_at.desc(), DocumentImport.id.desc()
    )
    return list(db.scalars(stmt).all())


def list_tax_documents(db: Session) -> List[TaxDocument]:
    """W-2 and 1099 tax records, newest tax year first (Tax Center feed)."""
    stmt = select(TaxDocument).order_by(
        TaxDocument.tax_year.desc(),
        TaxDocument.updated_at.desc(),
        TaxDocument.id.desc(),
    )
    return list(db.scalars(stmt).all())
def delete_document(db: Session, document_id: int) -> bool:
    """Delete one audit row (tax/mortgage rows are kept)."""
    row = db.get(DocumentImport, document_id)
    if row is None:
        return False
    db.delete(row)
    db.commit()
    return True


