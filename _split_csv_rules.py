"""One-shot slice-19 extractor: process_csv.py → csv_rules/ submodules.

Cuts the 2,529-line CSV import service's RULE family (the alias store,
the category-resolution chain, the merchant-rule CRUD + re-run engine and
the AI propose/accept gate — ~730 lines) into focused modules by VERBATIM
line ranges (no transcription), then rewrites the remaining import service
+ appends the re-export facade.

All ranges are 1-based inclusive against the PRE-SPLIT
``api/services/process_csv.py`` (recovered from git when re-running).

Cross-half helpers (resolved by inspection):

* ``ZERO`` — each half defines its own ``ZERO = Decimal("0.00")`` (the
  repo convention: eleven services define their own ZERO).
* ``_collapse`` / ``CATEGORY_NAME_MAX_LENGTH`` — the rules half defines
  its own copies (used at 2 sites inside the cut ranges).
* ``_collapse_label`` — MOVED to gate.py verbatim (its only caller, the
  family grouping at orig line 2231, lives in the gate cut; it stays a
  thin alias over ``pipeline_identity.collapse_label``).
* ``_read_csv`` / ``_resolve_mapping`` / ``_parse_date`` / ``_parse_amount``
  / ``_row_amount`` — stay in process_csv (they are the CSV parse family
  the preview path owns). gate imports them LAZILY inside its two
  functions (the codebase's established pattern for ``ai_gate`` /
  ``tracker`` / ``classify``'s ``_parse_date``), which breaks the
  gate → process_csv → gate cycle.
"""
from pathlib import Path

ROOT = Path(__file__).parent
SRC = Path("/tmp/pcs_orig.py")  # the PRE-SPLIT service (git HEAD)
OUT = ROOT / "api" / "services" / "csv_rules"

src = SRC.read_text(encoding="utf-8").splitlines(keepends=True)


def block(start: int, end: int) -> str:
    """1-based inclusive line range, verbatim."""
    return "".join(src[start - 1 : end])


def header(title: str, imports: str) -> str:
    return f'"""{title}"""\n\nfrom __future__ import annotations\n\n{imports}'


ALIASES_KEY_LINE = (
    "#: KVState key holding the bank-category alias map: a JSON object mapping\n"
    '#: alias keys (``category_alias_key`` slugs) to\n'
    '#: ``{"bank_category": ..., "category": ...}`` records. No migration — the\n'
    '#: same table the section settings persist through.\n'
    'ALIASES_KEY = "bank_category_aliases"\n'
)

CATCHALL_BLOCK = (
    "#: The catchall categories the re-run engine re-tags out of (the same set\n"
    "#: :func:`rerun_rule_engine` uses — duplicated here because the accept path\n"
    "#: counts its own re-run delta; keep the two in sync).\n"
    '_ACCEPT_CATCHALLS = frozenset({"Other Expenses", "Uncategorized"})\n'
    "\n"
    "#: Up to this many example descriptions per proposed family (the gate's\n"
    "#: context stays small; the UI shows the same count).\n"
    "_MAX_SUGGESTION_EXAMPLES = 3\n"
)

SHARED_DEFS = (
    'ZERO = Decimal("0.00")\n'
    "\n\n"
    "#: ``FinancialCategory.name`` is capped at 80 characters; proposed new\n"
    "#: category names are truncated to this limit.\n"
    "CATEGORY_NAME_MAX_LENGTH = 80\n"
    "\n\n"
    "def _collapse(text: str) -> str:\n"
    '    return " ".join(text.strip().split())\n'
)

# ---------------------------------------------------------------------------
# rules.py — the alias store + the resolution chain + the rule engine
# ---------------------------------------------------------------------------
RULES_IMPORTS = """import json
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
"""

RULES_TITLE = (
    "The category-resolution chain + the alias store + the merchant-rule\n"
    "engine (§12.7zzz19).\n\n"
    "MOVED from ``api/services/process_csv.py``: the bank-category alias\n"
    "store (the KVState map), the deterministic resolution chain (alias →\n"
    "bank label → squashed/mapped → token-subset → new proposal, the S2\n"
    "transfer patterns, the §12.7c Refund sink, the merchant rules, the\n"
    "sign fallback), the merchant-rule CRUD and the re-run engine. The\n"
    "``process_csv`` module re-exports the public surface; the CSV parse\n"
    "helpers (``_read_csv`` / ``_resolve_mapping`` / ``_row_amount``) stay\n"
    "behind — the gate imports them lazily.\n"
)

RULES_BODY = (
    SHARED_DEFS
    + "\n\n"
    + ALIASES_KEY_LINE
    + "\n\n"
    + block(101, 104)  # RuleConflictError
    + "\n\n"
    + block(333, 340)  # the vocabulary re-export block (the chain's call sites + the tests)
    + "\n\n"
    + block(343, 553)  # alias CRUD + _category_map … _resolve_transfer_category
    + "\n\n"
    + block(556, 838)  # _suggest_category + resolve_bank_category
    + "\n\n"
    + block(1961, 2128)  # merchant rules CRUD + rerun_rule_engine
)

# ---------------------------------------------------------------------------
# gate.py — the AI propose/accept approval flow
# ---------------------------------------------------------------------------
GATE_IMPORTS = """from datetime import date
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
"""

GATE_TITLE = (
    "The AI-proposes-a-category-and-rule approval flow (§12.7zzz19).\n\n"
    "MOVED from ``api/services/process_csv.py``: the unruled-family\n"
    "grouping (the CSV re-parse + the shared row-based grouping), the\n"
    "category gate call (the omlx gate — lazily imported, this module\n"
    "stays LLM-free on import), the deterministic validation chain and\n"
    "the accept path (the idempotent category create + the rule seed +\n"
    "the per-rule re-run). The CSV parse helpers stay behind in\n"
    "``process_csv`` and are imported lazily (the gate→process_csv cycle\n"
    "would otherwise close; the codebase's established pattern).\n"
)

GATE_BODY = (
    CATCHALL_BLOCK
    + "\n\n"
    + block(1256, 1258)  # _collapse_label — the gate's only caller (orig 2231)
    + "\n\n"
    + block(2145, 2529)  # the whole family: _unruled_families … accept_category_suggestion
)

# The lazy-parse-helper patches (the gate→process_csv cycle breaker).
GATE_PATCHES = [
    (
        "    headers, raw_rows = _read_csv(payload.csv_text)\n"
        '    mapping = _resolve_mapping(headers, payload.mapping)\n',
        "    from api.services.process_csv import _read_csv, _resolve_mapping\n"
        "\n"
        "    headers, raw_rows = _read_csv(payload.csv_text)\n"
        "    mapping = _resolve_mapping(headers, payload.mapping)\n",
    ),
    (
        '        day = _parse_date(values.get(mapping["date"] or "", ""))\n',
        "        from api.services.process_csv import _parse_date\n"
        "\n"
        '        day = _parse_date(values.get(mapping["date"] or "", ""))\n',
    ),
    (
        "        amount = _row_amount(values, mapping, [])\n",
        "        from api.services.process_csv import _row_amount\n"
        "\n"
        "        amount = _row_amount(values, mapping, [])\n",
    ),
    (
        "        day = _parse_date(row.date)\n",
        "        from api.services.process_csv import _parse_date, _parse_amount\n"
        "\n"
        "        day = _parse_date(row.date)\n",
    ),
    (
        "        amount = _parse_amount(row.amount)\n",
        "        amount = _parse_amount(row.amount)\n",
    ),
]

# ---------------------------------------------------------------------------
# The rewritten process_csv.py — the import service (minus the rule family)
# ---------------------------------------------------------------------------
PCS_IMPORTS = """import csv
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
"""

PCS_CONSTANTS = (
    block(73, 89)  # ZERO / CENT / IMPORT_SOURCE / STATEMENT_IMPORT_SOURCE / _DATE_FORMATS / _HASH_WHITESPACE
    + "\n"
    + block(96, 98)  # CATEGORY_NAME_MAX_LENGTH + comment
    + "\n"
)

PCS_BODY = (
    block(105, 111)  # _normalize_header + _collapse
    + "\n\n"
    + block(113, 341)  # parse/mapping helpers + the vocabulary re-export block
    + "\n\n"
    + block(451, 459)  # _category_bucket_map (the bucket map — NOT the chain)
    + "\n\n"
    + block(841, 1255)  # import_hash … _transaction_bucket (_collapse_label
    #  at 1256–1258 is DEAD here — its only caller was the gate family —
    #  so it moves to gate.py instead of staying behind)
    + "\n\n"
    + block(1259, 1960)  # _plan_import … purge_orphan_transfers
    + "\n\n"
    + block(2130, 2133)  # the §12.7y-next section banner ONLY (the constants
    #  at 2135–2143 moved to gate.py's CATCHALL_BLOCK — duplicating them
    #  here would F811 against the facade re-export below).
)

# ---------------------------------------------------------------------------
# The facade appended to the rewritten process_csv.py
# ---------------------------------------------------------------------------
FACADE = '''

# ---------------------------------------------------------------------------
# §12.7zzz19: the rule family's re-export surface — the router, the
# documents bridge and the tests keep ``process_csv_service.<name>`` working
# unchanged; the implementations live in ``api.services.csv_rules``.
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
'''

OUT.mkdir(parents=True, exist_ok=True)

rules_text = header(RULES_TITLE, RULES_IMPORTS) + "\n\n" + RULES_BODY
(OUT / "rules.py").write_text(rules_text, encoding="utf-8")
print(f"rules.py: {len(rules_text.splitlines())} lines")

gate_text = header(GATE_TITLE, GATE_IMPORTS) + "\n\n" + GATE_BODY
for old, new in GATE_PATCHES:
    if gate_text.count(old) != 1:
        raise SystemExit(f"gate patch anchor found {gate_text.count(old)}x: {old!r}")
    gate_text = gate_text.replace(old, new)
(OUT / "gate.py").write_text(gate_text, encoding="utf-8")
print(f"gate.py: {len(gate_text.splitlines())} lines")

(OUT / "__init__.py").write_text(
    '"""§12.7zzz19: the CSV import service\'s rule family (alias store +\n'
    "resolution chain, the merchant-rule engine, the AI approval gate).\n\n"
    "MOVED from ``api/services/process_csv.py`` behind the verbatim-cut\n"
    "split; ``process_csv`` re-exports the public surface so the router,\n"
    "the documents bridge and the tests keep their import paths.\n"
    '"""\n',
    encoding="utf-8",
)

pcs_text = (
    '"""CSV bank imports: parse, preview, plan, commit + the batch history.\n\n'
    "§12.7zzz19: the RULE family (the alias store, the category-resolution\n"
    "chain, the merchant-rule CRUD + re-run engine and the AI\n"
    "propose/accept gate) moved to :mod:`api.services.csv_rules` — this\n"
    "module keeps the CSV parse/mapping helpers, the preview/plan/commit\n"
    "pipeline and the batch history, and RE-EXPORTS the rule family's\n"
    "public surface at the bottom (the router/documents bridge/tests keep\n"
    "``process_csv_service.<name>`` working unchanged).\n"
    '"""\n\n'
    "from __future__ import annotations\n\n"
    + PCS_IMPORTS
    + "\n\n"
    + PCS_CONSTANTS
    + "\n\n"
    + PCS_BODY
    + FACADE
)
(ROOT / "api" / "services" / "process_csv.py").write_text(pcs_text, encoding="utf-8")
print(f"process_csv.py: {len(pcs_text.splitlines())} lines")
