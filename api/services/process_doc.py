"""Document extraction pipeline — the facade (§12.7zzz12).

The 3,939-line service moved into ``api/services/documents/`` (one
concern per file: the extraction schemas, the text/OCR chain, the shape
reconciler, the four kind families and the main pipeline). This module
keeps the OLD import surface intact — every router, pipeline stage and
test keeps ``from api.services import process_doc`` /
``from api.services.process_doc import …`` working unchanged; the
names below are pure re-exports.

The module layout:

- ``documents/schemas.py`` — the seven extraction Pydantic models +
  ``DocumentPreviewError`` / ``EditedFieldsError``.
- ``documents/parsing.py`` — the PDF/text triage chain, OCR, the
  account-label suggestion, the boilerplate stripper, the local-LLM
  probe.
- ``documents/reconcile.py`` — the shape-repair chain + the W-2/1099/
  bank prompts and warning checks.
- ``documents/mortgage.py`` — the mortgage family (prompt, warnings,
  coerce, fingerprint-upsert commit, schedule suggestions, payoff plan,
  statement delete).
- ``documents/bank.py`` — the bank family (prompt, warnings, coerce,
  the CSV bridge, account resolution/creation, the commit + ``process_bank``).
- ``documents/tax.py`` — the tax family (box-map warnings, the ledger
  DIV cross-check, the W-2/1099 upserts).
- ``documents/core.py`` — the main pipeline (extraction, preview,
  ``commit_document``'s dispatch, lists, deletes, account-identity
  matching).
"""
from __future__ import annotations

from api.services.documents.bank import (
    _BankCommitAccumulator,
    _bank_account_groups,
    _bank_bridge_csv,
    _commit_bank,
    _commit_bank_group,
    _coerce_bank,
    _effective_row_account,
    _ending_as_of_date,
    _group_row_index,
    _latest_statement_balance,
    _parse_ending_balance,
    _resolve_group_account_ids,
    _statement_as_of_date,
    _statement_balance,
    _store_account_balance,
    bank_prompt,
    bank_warnings,
    process_bank,
)
from api.services.documents.core import (
    _ACCOUNT_PRODUCT_KINDS,
    _build_preview,
    _classify_account_type,
    _extract_fields,
    _KIND_FIELDS_MODELS,
    _match_account_labels,
    _suggest_account_kinds,
    _validate_edited_fields,
    commit_document,
    decode_raw_base64,
    delete_document,
    duplicate_check,
    list_documents,
    list_tax_documents,
    match_label,
    preview_document,
)
from api.services.documents.mortgage import (
    _clamp_day_into_month,
    _coerce_mortgage,
    _commit_mortgage,
    _month_delta,
    _payoff_duration_months,
    delete_mortgage_statement,
    list_mortgage_statements,
    mortgage_payoff_plan,
    mortgage_prompt,
    mortgage_schedule_suggestion,
    mortgage_warnings,
)
from api.services.documents.parsing import (
    _filename_stem,
    _parse_tesseract_tsv_confidence,
    _prefer_numbered_label,
    extract_pdf_text,
    llm_host_is_local,
    LOCAL_HOST_MARKERS,
    ocr_pdf_pages,
    prepare_document_text,
    sniff_pdf,
    suggest_account_label,
)
from api.services.documents.reconcile import (
    _is_scalar_type,
    _money_text,
    _reconcile_and_validate,
    _reconcile_shape,
    tax1099_prompt,
    tax1099_warnings,
    w2_prompt,
    w2_warnings,
)
from api.services.documents.schemas import (
    ActivityRow,
    BankRow,
    BankStatementFields,
    DocumentPreviewError,
    EditedFieldsError,
    LoanFields,
    PaymentHistoryRow,
    Tax1099Fields,
    W2Fields,
)
from api.services.documents.tax import (
    _entry_year,
    _ledger_dividend_total,
    _tax1099_commit_warnings,
    _TAX1099_BOX_MAP,
    _upsert_tax_document,
    _upsert_w2_tax_document,
)

# --- the module-level constants + the router ------------------------------
# The constants live in the family modules that own them; the facade
# re-exports the ones the external surface reads (the router + the
# documents family pin them through here).
from api.services.documents.parsing import (
    ACCOUNT_LABEL_MAX_CHARS,
    ALLOWED_PDF_CONTENT_TYPES,
    ALLOWED_TEXT_SUFFIXES,
    DOCUMENT_KINDS,
    MAX_BANK_ROWS,
    MAX_PDF_PAGES,
    MAX_TEXT_CHARS,
    MAX_UPLOAD_BYTES,
    strip_boilerplate,
    subprocess,  # noqa: F401 — the seam ``parsing`` resolves its PDF hooks through (sys.modules)
)
from api.services.documents.reconcile import (
    _duplicate_echo_warnings,
)
from api.services.documents.tax import (
    _W2_MONEY_FIELDS,
)
from api.services.documents.mortgage import (
    _PAYMENT_HISTORY_MONEY_FIELDS,
)
from api.models import DocumentImport  # noqa: F401 — the seam the commit path patches

__all__ = [
    "ACCOUNT_LABEL_MAX_CHARS",
    "ALLOWED_PDF_CONTENT_TYPES",
    "ALLOWED_TEXT_SUFFIXES",
    "DOCUMENT_KINDS",
    "LOCAL_HOST_MARKERS",
    "MAX_BANK_ROWS",
    "MAX_PDF_PAGES",
    "MAX_TEXT_CHARS",
    "MAX_UPLOAD_BYTES",
    "_ACCOUNT_PRODUCT_KINDS",
    "_KIND_FIELDS_MODELS",
    "_PAYMENT_HISTORY_MONEY_FIELDS",
    "_TAX1099_BOX_MAP",
    "_W2_MONEY_FIELDS",
    "ActivityRow",
    "BankRow",
    "BankStatementFields",
    "DocumentPreviewError",
    "EditedFieldsError",
    "LoanFields",
    "PaymentHistoryRow",
    "Tax1099Fields",
    "W2Fields",
    "_BankCommitAccumulator",
    "_bank_account_groups",
    "_bank_bridge_csv",
    "_build_preview",
    "_clamp_day_into_month",
    "_classify_account_type",
    "_coerce_bank",
    "_coerce_mortgage",
    "_commit_bank",
    "_commit_bank_group",
    "_commit_mortgage",
    "_duplicate_echo_warnings",
    "_effective_row_account",
    "_ending_as_of_date",
    "_entry_year",
    "_extract_fields",
    "_filename_stem",
    "_group_row_index",
    "_is_scalar_type",
    "_latest_statement_balance",
    "_ledger_dividend_total",
    "_match_account_labels",
    "_money_text",
    "_month_delta",
    "_parse_ending_balance",
    "_parse_tesseract_tsv_confidence",
    "_payoff_duration_months",
    "_prefer_numbered_label",
    "_reconcile_and_validate",
    "_reconcile_shape",
    "_resolve_group_account_ids",
    "_statement_as_of_date",
    "_statement_balance",
    "_store_account_balance",
    "_suggest_account_kinds",
    "_tax1099_commit_warnings",
    "_upsert_tax_document",
    "_upsert_w2_tax_document",
    "_validate_edited_fields",
    "bank_prompt",
    "bank_warnings",
    "commit_document",
    "decode_raw_base64",
    "delete_document",
    "delete_mortgage_statement",
    "duplicate_check",
    "extract_pdf_text",
    "list_documents",
    "list_mortgage_statements",
    "list_tax_documents",
    "llm_host_is_local",
    "match_label",
    "mortgage_payoff_plan",
    "mortgage_prompt",
    "mortgage_schedule_suggestion",
    "mortgage_warnings",
    "ocr_pdf_pages",
    "prepare_document_text",
    "preview_document",
    "process_bank",
    "sniff_pdf",
    "strip_boilerplate",
    "suggest_account_label",
    "tax1099_prompt",
    "tax1099_warnings",
    "w2_prompt",
    "w2_warnings",
]
