"""One-shot slice-12 extractor: process_doc.py → documents/ submodules.

Cuts the 3,939-line service into seven focused modules by VERBATIM line
ranges (no transcription), then writes the re-export facade.

All ranges are 1-based inclusive against the PRE-SPLIT
``api/services/process_doc.py`` (recovered from git when re-running).
"""
from pathlib import Path

ROOT = Path(__file__).parent
SRC = Path("/tmp/pd_orig.py")  # the PRE-SPLIT service (git HEAD)
OUT = ROOT / "api" / "services" / "documents"

src = SRC.read_text(encoding="utf-8").splitlines(keepends=True)


def block(start: int, end: int) -> str:
    """1-based inclusive line range, verbatim."""
    return "".join(src[start - 1 : end])


HEADER = '"""{title}"""\n\nfrom __future__ import annotations\n\n'

MODULES: dict[str, dict] = {}

# --- schemas.py ---------------------------------------------------------
# 179-186: DocumentPreviewError + EditedFieldsError
# 123-152: the four money-field tuples (the shared coercion vocab — every
#          family's coerce loop reads them; schemas is the no-cycle home)
# 623-1173: the seven extraction schemas (W2Fields … BankStatementFields)
MODULES["schemas"] = {
    "title": (
        "The document extraction Pydantic schemas (the LLM's output shapes).\n\n"
        "§12.7zzz12: MOVED from ``api/services/process_doc.py`` — the seven\n"
        "extraction models (W2Fields, Tax1099Fields, PaymentHistoryRow,\n"
        "ActivityRow, LoanFields, BankRow, BankStatementFields) + the two\n"
        "error types. Every field description is the extraction contract\n"
        "(it rides ``model_json_schema()`` into the prompt).\n"
    ),
    "imports": """
from decimal import Decimal
from typing import List, Literal, Optional

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
)
""",
    "body": (
        block(179, 186)
        + "\n"
        + block(123, 139)  # _W2_MONEY_FIELDS + _TAX1099_MONEY_FIELDS
        + "\n"
        + block(154, 176)  # _MORTGAGE_MONEY_FIELDS + _PAYMENT_HISTORY_MONEY_FIELDS
        + "\n"
        + block(623, 1173)
    ),
}

# --- parsing.py ---------------------------------------------------------
# 90-122: the module constants + the account-label regexes + the OCR
#         thresholds
# 178-620: the OCR/text chain (+ LOCAL_HOST_MARKERS, llm_host_is_local,
#          the boilerplate stripper)
MODULES["parsing"] = {
    "title": (
        "File sniffing, text extraction and OCR (deterministic; degrades fail-safe).\n\n"
        "§12.7zzz12: MOVED from ``api/services/process_doc.py`` — the PDF/\n"
        "text triage chain (``sniff_pdf``, ``extract_pdf_text``,\n"
        "``ocr_pdf_pages``, ``prepare_document_text``), the account-label\n"
        "suggestion + ``suggest_account_label``, the boilerplate stripper\n"
        "and the local-LLM-host probe.\n"
    ),
    "imports": """
import csv
import io
import logging
import os
import re
import subprocess
import tempfile
from decimal import Decimal, InvalidOperation
from typing import List, Optional, Tuple

logger = logging.getLogger(__name__)
""",
    "body": block(90, 122) + block(178, 620),
}

# --- reconcile.py -------------------------------------------------------
# 1187-1395: the shape-repair chain
# 1403-1425: w2_prompt + tax1099_prompt
# 1491-1564: _money_text + w2_warnings + tax1099_warnings
# 1623-1659: _duplicate_echo_warnings
MODULES["reconcile"] = {
    "title": (
        "The deterministic shape reconciler + the W-2/1099 prompts and warning checks.\n\n"
        "§12.7zzz12: MOVED from ``api/services/process_doc.py`` — the\n"
        "shape-repair chain (``_reconcile_shape`` /\n"
        "``_reconcile_and_validate``), the W-2/1099 prompt builders and\n"
        "the W-2/1099 warning checks. The mortgage + bank families carry\n"
        "their own prompt/warnings in ``mortgage.py`` / ``bank.py`` (their\n"
        "consumers live there).\n"
    ),
    "imports": """
import re
from decimal import Decimal, ROUND_HALF_UP
from typing import (
    Any,
    Dict,
    List,
    Literal,
    Optional,
    Tuple,
    Union,
    get_args,
    get_origin,
)

from pydantic import BaseModel

from api.database import money
from api.services import process_csv as process_csv_service
from api.services.documents.parsing import MAX_BANK_ROWS
from api.services.documents.schemas import (
    _TAX1099_MONEY_FIELDS,
    _W2_MONEY_FIELDS,
    BankStatementFields,
    Tax1099Fields,
    W2Fields,
)
from api.statement_map import TAX1099_MAP, W2_MAP, render_sections
""",
    "body": (
        block(1187, 1395)
        + block(1403, 1425)
        + block(1491, 1564)
        + block(1623, 1659)
        + block(1662, 1683)  # _coerce_w2 + _coerce_tax1099
    ),
}

# --- mortgage.py --------------------------------------------------------
# 1427-1456: mortgage_prompt
# 1567-1595: mortgage_warnings
# 1685-1764: _coerce_mortgage
# 2559-2690: _commit_mortgage
# 3654-3912: list_mortgage_statements … mortgage_payoff_plan (+ the
#            planner constants)
# 3924-end: delete_mortgage_statement
MODULES["mortgage"] = {
    "title": (
        "The mortgage family: prompt, warnings, coerce, commit, schedule suggestions, payoff plan.\n\n"
        "§12.7zzz12: MOVED from ``api/services/process_doc.py`` — the whole\n"
        "mortgage kind: its prompt + ``mortgage_warnings`` + ``_coerce_mortgage``\n"
        "(they live here, not in ``reconcile.py``, because the commit and\n"
        "the schedule planner are the family's consumers), the\n"
        "fingerprint-upsert commit, the schedule-suggestion/planner pair\n"
        "and the statement delete.\n"
    ),
    "imports": """
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, List, Optional

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from api.database import money, parse_decimal
from api.models import (
    MortgageStatement,
    MortgageStatementActivity,
    MortgageStatementPayment,
)
from api.services.documents.bank import _parse_date
from api.services.documents.reconcile import _money_text
from api.services.documents.schemas import (
    _MORTGAGE_MONEY_FIELDS,
    _PAYMENT_HISTORY_MONEY_FIELDS,
    ActivityRow,
    LoanFields,
    PaymentHistoryRow,
)
from api.statement_map import MORTGAGE_MAP, render_sections

#: §12.7zzz12: the quantize scale the ``_coerce_mortgage`` legs ride
#: (moved with the family — ``parsing._RATE_SCALE`` stays the OCR one).
_RATE_SCALE = Decimal("0.0001")
""",
    "body": (
        block(1427, 1456)
        + block(1567, 1595)
        + block(1685, 1764)
        + block(2559, 2690)
        + block(3654, 3912)
        + block(3924, len(src))
    ),
}

# --- bank.py -------------------------------------------------------------
# 1458-1485: bank_prompt
# 1597-1621: bank_warnings
# 1766-1782: _coerce_bank
# 1784-1813: _effective_row_account + _bank_account_groups
# 2692-3194: _parse_date … _commit_bank (+ _ENDING_DATE_FORMATS)
# 3375-3619: process_bank
# 3621-3634: _group_row_index
MODULES["bank"] = {
    "title": (
        "The bank-statement family: prompt, warnings, coerce, CSV bridge, account resolution, commit.\n\n"
        "§12.7zzz12: MOVED from ``api/services/process_doc.py`` — the whole\n"
        "bank kind: its prompt + ``bank_warnings`` + ``_coerce_bank``, the\n"
        "bridge CSV + the ending-balance helpers, the account-group\n"
        "resolution/creation chain, the commit accumulator +\n"
        "``_commit_bank_group``/``_commit_bank`` and the ``process_bank``\n"
        "dry run.\n"
    ),
    "imports": """
import logging
from datetime import date, datetime, UTC
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from api.database import money, parse_decimal
from api.models import (
    Account,
    Transaction,
)
from api.pipeline import identity as pipeline_identity
from api.pipeline import pair as pipeline_pair
from api.schemas import (
    AccountCreate,
    AccountResponse,
    AccountSpec,
    AiCategorySuggestion,
    CommittedAccountLabel,
    DocumentCommitRequest,
    ImportCommitRequest,
    ImportCommitRow,
    ImportPreviewRequest,
    ImportProcessRequest,
    ImportProcessResponse,
    ProcessedInputRow,
    ProcessedRow,
)
from api.services import process_csv as process_csv_service
from api.services.documents.parsing import MAX_BANK_ROWS
from api.services.documents.reconcile import _duplicate_echo_warnings
from api.services.documents.schemas import (
    BankRow,
    BankStatementFields,
    EditedFieldsError,
)
from api.statement_map import BANK_MAP, render_sections

logger = logging.getLogger(__name__)
""",
    "body": (
        block(1458, 1485)
        + block(1597, 1621)
        + block(1766, 1782)
        + block(1784, 1813)
        + block(2692, 3194)
        + block(3375, 3619)
        + block(3621, 3634)
    ),
}

# --- tax.py --------------------------------------------------------------
# 122-153: _OCR_LOW_CONFIDENCE_WARNING_CAP + _W2_MONEY_FIELDS +
#          _TAX1099_MONEY_FIELDS + _TAX1099_BOX_MAP (+ comments)
# 1415-1425: tax1099_prompt
# 1533-1565: tax1099_warnings
# 2418-2557: _entry_year … _upsert_w2_tax_document
MODULES["tax"] = {
    "title": (
        "The tax family: the W-2/1099 commit warnings + the upserts.\n\n"
        "§12.7zzz12: MOVED from ``api/services/process_doc.py`` — the tax\n"
        "kind's DB side: the money-field/box-map constants, the ledger\n"
        "DIV cross-check warnings and the two fingerprint upserts (the\n"
        "W-2 upsert reuses the 1099 box-map columns). The tax PROMPT +\n"
        "extraction warnings ride ``reconcile.py`` with the shape chain.\n"
    ),
    "imports": """
import logging
from datetime import date, datetime
from decimal import Decimal
from typing import Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from api.database import money, parse_decimal
from api.models import LedgerEntry, TaxDocument
from api.services.documents.reconcile import _money_text
from api.services.documents.schemas import (
    _W2_MONEY_FIELDS,
    Tax1099Fields,
    W2Fields,
)
from api.statement_map import TAX1099_MAP, render_sections

logger = logging.getLogger(__name__)
""",
    "body": (
        block(122, 122)  # the OCR cap comment line belongs to parsing's 90-122
        + block(140, 153)  # _TAX1099_BOX_MAP (+ its comment) — tax-only
        + block(1415, 1425)
        + block(1533, 1565)
        + block(2418, 2557)
    ),
}

# --- core.py ---------------------------------------------------------------
# 1175-1181: _KIND_FIELDS_MODELS (+ its comment)
# 154-177: the mortgage/tax money-field tuples (shared coercion vocab)
# 1816-2345: _PreviewLegRow … _classify_account_type + the
#            _ACCOUNT_PRODUCT_KINDS re-export
# 2347-2417: preview_document, decode_raw_base64, duplicate_check
# 3196-3373: commit_document
# 3636-3651: list_documents + list_tax_documents
# 3914-3923: delete_document
MODULES["core"] = {
    "title": (
        "The main pipeline: extraction, preview, commit, lists and deletes.\n\n"
        "§12.7zzz12: MOVED from ``api/services/process_doc.py`` — the LLM\n"
        "extraction + edited-fields validation, the preview build, the\n"
        "duplicate check, ``commit_document``'s dispatch, the list/delete\n"
        "entry points and the account-identity matching helpers. The\n"
        "family specifics (the mortgage commit, the bank commit) live in\n"
        "``mortgage.py`` / ``bank.py``.\n"
    ),
    "imports": """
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
""",
    "body": (
        block(1175, 1181)
        + block(1816, 2345)
        + block(2347, 2417)
        + block(3196, 3373)
        + block(3636, 3651)
        + block(3914, 3923)
    ),
}

OUT.mkdir(parents=True, exist_ok=True)

#: Post-generation patches: the lines that need a manual touch AFTER the
#: verbatim cut (the split script owns the whole generation, so a
#: hand-edit to a generated file is lost on the next run).
PATCHES: dict[str, list[tuple[str, str]]] = {
    "parsing": [
        (
            """    if content_type in ALLOWED_PDF_CONTENT_TYPES or suffix == ".pdf":
        page_texts = extract_pdf_text(raw)
        if len(page_texts) > MAX_PDF_PAGES:
            raise ValueError(f"PDF exceeds the {MAX_PDF_PAGES}-page limit")
        if not any(page.strip() for page in page_texts):
            # Scanned/image-only PDF: try OCR (fail-safe degrades to []).
            ocr_texts, ocr_confidences = ocr_pdf_pages(raw)
            if any(page.strip() for page in ocr_texts):
                return ocr_texts, "pdf-ocr", ocr_confidences
            return [], "pdf-no-text-layer", []
        return page_texts, "pdf-text-layer", []
""",
            """    if content_type in ALLOWED_PDF_CONTENT_TYPES or suffix == ".pdf":
        # §12.7zzz12: resolve the two PDF hooks through the process_doc
        # facade — the tests monkeypatch ``process_doc_service.<hook>``,
        # and pre-split THIS module was the facade (name resolution went
        # through the patched module). Falls back to this module's own
        # globals when the facade is not loaded.
        import sys

        _facade = sys.modules.get("api.services.process_doc")
        _extract_hook = (
            getattr(_facade, "extract_pdf_text", None) or extract_pdf_text
        )
        _ocr_hook = getattr(_facade, "ocr_pdf_pages", None) or ocr_pdf_pages
        page_texts = _extract_hook(raw)
        if len(page_texts) > MAX_PDF_PAGES:
            raise ValueError(f"PDF exceeds the {MAX_PDF_PAGES}-page limit")
        if not any(page.strip() for page in page_texts):
            # Scanned/image-only PDF: try OCR (fail-safe degrades to []).
            ocr_texts, ocr_confidences = _ocr_hook(raw)
            if any(page.strip() for page in ocr_texts):
                return ocr_texts, "pdf-ocr", ocr_confidences
            return [], "pdf-no-text-layer", []
        return page_texts, "pdf-text-layer", []
""",
        ),
    ],
    "bank": [
        (
            """    fields_model, field_warnings = _validate_edited_fields(
        payload.kind, payload.fields
    )
    assert isinstance(fields_model, BankStatementFields)
    warnings: List[str] = list(field_warnings)

    # S1 binding (same as the commit): the statement's account labels map
    # to bound accounts row-by-row — the request-level bind for every
    # group. The row-level re-link (``BankRow.account_id``) wins over the""",
            """    # §12.7zzz12: lazy — ``core`` imports this module (the commit
    # dispatch), so a module-level back-import would cycle.
    from api.services.documents.core import _validate_edited_fields

    fields_model, field_warnings = _validate_edited_fields(
        payload.kind, payload.fields
    )
    assert isinstance(fields_model, BankStatementFields)
    warnings: List[str] = list(field_warnings)

    # S1 binding (same as the commit): the statement's account labels map
    # to bound accounts row-by-row — the request-level bind for every
    # group. The row-level re-link (``BankRow.account_id``) wins over the""",
        ),
    ],
}

for name, spec in MODULES.items():
    text = HEADER.format(title=spec["title"]) + spec["imports"] + "\n" + spec["body"]
    for old, new in PATCHES.get(name, []):
        assert old in text, f"{name}: patch target missing"
        text = text.replace(old, new, 1)
    (OUT / f"{name}.py").write_text(text, encoding="utf-8")
    print(f"{name}.py: {len(text.splitlines())} lines")
print("done")