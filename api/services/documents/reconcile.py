"""The deterministic shape reconciler + the W-2/1099 prompts and warning checks.

§12.7zzz12: MOVED from ``api/services/process_doc.py`` — the
shape-repair chain (``_reconcile_shape`` /
``_reconcile_and_validate``), the W-2/1099 prompt builders and
the W-2/1099 warning checks. The mortgage + bank families carry
their own prompt/warnings in ``mortgage.py`` / ``bank.py`` (their
consumers live there).
"""

from __future__ import annotations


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

#
# The LLM's ``format`` payload constrains JSON-ness but NOT the key shape:
# a model with strong document priors re-derives its own schema (a nested
# ``institution``/``statement`` tree for a bank statement, an ``employer``
# dict for a W-2, ``servicer_name`` for a mortgage). ``extra="ignore"`` then
# either DROPS the unknown tree silently (the combined-NFCU "0 rows" bug) or
# fails the whole extraction on one renamed required key. The reconciler is
# the missing normalization layer between the raw JSON and the validator:
# the LLM proposes, the reconciler normalizes, the schema validates. Pure
# and deterministic — no LLM, no HTTP — so every repair is a test pin.


#: Alias families: target schema field → the model's alternate spellings.
#: Keyed by the TARGET field name (not the kind), so a new statement type
#: reuses the same families. Each entry lists the spellings the model has
#: been observed emitting; the first present-and-non-empty value wins, and a
#: target the model already set correctly is never overwritten.
_SHAPE_ALIASES: Dict[str, Tuple[str, ...]] = {
    "lender": ("lender_name", "servicer", "servicer_name", "loan_servicer", "servicer_company"),
    "remaining_balance": ("outstanding_principal", "principal_balance", "unpaid_balance"),
    "form": ("form_type", "form_name", "type"),
    "payer": ("payer_name", "issuer", "issuer_name"),
    "tin": ("payer_tin", "payer_taxpayer_id", "payer_ein"),
    "ein": ("employer_ein", "employer_id_number", "employer_id"),
    "employer": ("employer_name", "company", "company_name"),
    "account": ("account_name", "account_label", "statement_account"),
    "account_type": ("product_type", "product", "account_kind"),
    "statement_date": ("date", "statement_period_end", "as_of_date"),
}

#: Keys whose value is a nested CONTAINER the reconciler may hoist from —
#: the model's "section" objects. A required scalar field the model nested
#: under one of these is pulled out (and the container's other children are
#: merged up when they match a schema field).
_HOIST_CONTAINER_KEYS: Tuple[str, ...] = (
    "statement",
    "accounts",
    "boxes",
    "sections",
    "summary",
    "institution",
)


def _is_scalar_type(annotation: object) -> bool:
    """True when a schema field's annotation is a scalar (str/int/Decimal/
    Literal/Optional-of-scalar) rather than a nested model or list. The
    reconciler unwraps a container ONLY onto a scalar field — a nested
    ``employer: {name: …}`` onto ``employer: str``, never onto a list."""
    origin = get_origin(annotation)
    if origin is list or origin is dict:
        return False
    if origin is Union or origin is Literal:
        return all(_is_scalar_type(arg) for arg in get_args(annotation))
    return annotation in (str, int, float, Decimal, bool) or annotation is type(None)


def _reconcile_shape(raw: object, schema_model: type[BaseModel]) -> Tuple[Dict[str, Any], List[str]]:
    """Repair the model's raw JSON into ``schema_model``'s declared shape.

    Returns ``(reconciled_dict, repairs)`` where ``repairs`` is the human-
    readable list of the repairs applied (rides the preview's ``warnings``
    so the user sees what was fixed). Three deterministic repairs, applied
    in order, each schema-driven (only touches fields the schema declares):

    1. **Nested-section hoisting** — a required scalar field the model
       nested inside a container (``employer: {name: …}``, or a bank
       ``statement.accounts[].transactions[]`` tree) is pulled to the top
       level. For the bank case the per-row ``account`` is stamped from the
       enclosing account's heading, exactly the combined-NFCU shape.
    2. **Box-dict flattening** — a ``boxes`` container's children are
       hoisted and ``box_N_x`` canonicalized to ``boxN_x``.
    3. **Alias families** — a target field the model renamed
       (``servicer_name`` → ``lender``) is mapped; the first present-and-
       non-empty alias wins and a correctly-set target is never overwritten.

    Never invents a value and never drops one the schema needs: a field the
    reconciler cannot place stays absent and the validator reports it (the
    corrective retry then re-asks with the named error).
    """
    if not isinstance(raw, dict):
        return {}, []
    repairs: List[str] = []
    working = dict(raw)
    properties = set(schema_model.model_fields.keys())

    # --- 1. scalar-field unwrap ------------------------------------------
    # A schema field declared SCALAR but the model nested it under a
    # container (``employer: {name: …, ein: …}``): pull the container's
    # name-like child onto the flat field AND merge its remaining children
    # up when they name other schema fields (``ein``). Runs BEFORE the
    # container hoist so a nested scalar field is never mistaken for a
    # section container.
    for key in list(working.keys()):
        value = working.get(key)
        if key not in properties or not isinstance(value, dict):
            continue
        field_type = schema_model.model_fields[key].annotation
        if not _is_scalar_type(field_type):
            continue
        for sub_key in ("name", key, f"{key}_name", "value", "label"):
            if sub_key in value and value[sub_key] not in (None, "", []):
                working[key] = value[sub_key]
                repairs.append(f"unwrapped '{key}.{sub_key}' onto '{key}'")
                break
        # Merge the container's remaining children onto sibling schema
        # fields (``employer.ein`` → ``ein``) so a nested W-2 employer
        # carries its EIN through too.
        for sub_key, sub_value in value.items():
            if sub_key in properties and sub_key not in working and sub_value not in (None, "", []):
                working[sub_key] = sub_value
                repairs.append(f"hoisted '{sub_key}' from '{key}'")

    # --- 2. nested-section hoisting --------------------------------------
    # A container key whose value is a dict/list: merge its children up when
    # they name a schema field. For the bank statement, hoist the nested
    # accounts[].transactions into a flat rows list, stamping each row's
    # account from its section heading. ``boxes`` is skipped here — it has
    # its own canonicalizing flattening step below.
    for key in list(working.keys()):
        if key not in _HOIST_CONTAINER_KEYS or key == "boxes":
            continue
        value = working.pop(key)
        if isinstance(value, dict):
            # Bank "statement" wrapper: recurse into its accounts.
            if key == "statement":
                inner, inner_repairs = _reconcile_shape(value, schema_model)
                working.update(inner)
                repairs.extend(inner_repairs)
                continue
            for sub_key, sub_value in value.items():
                if sub_key in properties and sub_key not in working:
                    working[sub_key] = sub_value
                    repairs.append(f"hoisted '{sub_key}' from '{key}'")
        elif isinstance(value, list):
            # "accounts": [ {…transactions…} ] → flat rows (+ account stamp).
            for section in value:
                if not isinstance(section, dict):
                    continue
                heading = str(
                    section.get("account_name")
                    or section.get("name")
                    or section.get("account")
                    or ""
                ).strip()
                transactions = section.get("transactions")
                if not isinstance(transactions, list):
                    continue
                rows = working.setdefault("rows", [])
                if not isinstance(rows, list):
                    continue
                for txn in transactions:
                    if not isinstance(txn, dict):
                        continue
                    row = dict(txn)
                    if heading and not str(row.get("account") or "").strip():
                        row["account"] = heading
                    rows.append(row)
                    repairs.append(f"hoisted a transaction from '{key}'")

    # --- 3. box-dict flattening ------------------------------------------
    boxes = working.pop("boxes", None)
    if isinstance(boxes, dict):
        for box_key, box_value in boxes.items():
            if not isinstance(box_key, str):
                continue
            canonical = re.sub(r"^box_(\d+)_", r"box\1_", box_key)
            if canonical in properties and canonical not in working:
                working[canonical] = box_value
                if canonical != box_key:
                    repairs.append(f"canonicalized '{box_key}' to '{canonical}'")

    # --- 4. alias families -----------------------------------------------
    for target, aliases in _SHAPE_ALIASES.items():
        if target in properties and target not in working:
            for alias in aliases:
                if alias in working and working[alias] not in (None, "", []):
                    working[target] = working.pop(alias)
                    repairs.append(f"mapped '{alias}' to '{target}'")
                    break
        else:
            # Target already set (or not a schema field): drop the alias so
            # a stale renamed key never rides into the validated model.
            for alias in aliases:
                if alias in working:
                    working.pop(alias)
                    break

    return working, repairs


def _reconcile_and_validate(
    parsed: object, schema_model: type[BaseModel]
) -> Tuple[Optional[BaseModel], List[str], Optional[str]]:
    """Reconcile + validate one parsed LLM reply.

    ``parsed`` is the fence-stripped, JSON-decoded reply (``extract.py``
    owns the parse so this module stays free of the fence logic). Returns
    ``(model, repairs, error)``: exactly one of ``model`` / ``error`` is
    populated. ``repairs`` lists the shape repairs the reconciler applied
    (empty when the model already emitted the right shape). On a validation
    failure the error is the Pydantic message — the caller feeds it back as
    the corrective retry's second chance.
    """
    reconciled, repairs = _reconcile_shape(parsed, schema_model)
    try:
        return schema_model.model_validate(reconciled), repairs, None
    except Exception as exc:
        return None, repairs, f"{type(exc).__name__} - {exc}"
def w2_prompt() -> str:
    """Extraction prompt for a Form W-2 (§12.7zw: conventions only — the
    field semantics ride the schema's ``Field(description=...)``).
    §12.7zpq: the declared section map (``W2_MAP``) is load-bearing — it
    rides the prompt like the mortgage map has since slice A."""
    return (
        "Extract the W-2 from the document as JSON matching the schema. "
        "Send every money value as a decimal string without currency "
        "symbols; use null when a box is absent.\n" + render_sections(W2_MAP)
    )


def tax1099_prompt() -> str:
    """Extraction prompt for a Form 1099-INT / 1099-DIV (§12.7zw: the
    field semantics ride the schema's ``Field(description=...)``).
    §12.7zpq: ``TAX1099_MAP`` is load-bearing (same contract as the
    W-2's)."""
    return (
        "Extract the 1099 from the document as JSON matching the schema. "
        "Send every money value as a decimal string without currency "
        "symbols; use null when a box is absent.\n" + render_sections(TAX1099_MAP)
    )

def _money_text(value: Decimal) -> str:
    return f"${value:,.2f}"


def w2_warnings(fields: W2Fields) -> List[str]:
    """Reconciliation warnings for one extracted W-2."""
    warnings: List[str] = []
    if not 1999 <= fields.tax_year <= 2100:
        warnings.append(
            f"Tax year {fields.tax_year} looks out of range (expected 1999-2100)."
        )
    if not fields.employer.strip():
        warnings.append("Employer name is empty; verify the W-2 issuer.")
    if fields.box3_ss_wages is not None and fields.box4_ss_tax is not None:
        expected = money(fields.box3_ss_wages * Decimal("0.062"), field="box4_ss_tax")
        if abs(fields.box4_ss_tax - expected) > Decimal("1.00"):
            warnings.append(
                "Box 4 withheld tax looks inconsistent with Box 3 wages "
                f"(expected about {_money_text(expected)})."
            )
    if fields.box5_medicare_wages is not None and fields.box6_medicare_tax is not None:
        expected = money(
            fields.box5_medicare_wages * Decimal("0.0145"), field="box6_medicare_tax"
        )
        if abs(fields.box6_medicare_tax - expected) > Decimal("1.00"):
            warnings.append(
                "Box 6 Medicare tax looks inconsistent with Box 5 wages "
                f"(expected about {_money_text(expected)})."
            )
    if (
        fields.box1_wages is not None
        and fields.box3_ss_wages is not None
        and fields.box5_medicare_wages is not None
        and fields.box1_wages > fields.box3_ss_wages + fields.box5_medicare_wages
    ):
        warnings.append(
            "Box 1 wages exceed Box 3 + Box 5 wages — unusual but legal "
            "(pre-tax deductions); worth a quick review."
        )
    return warnings


def tax1099_warnings(fields: Tax1099Fields) -> List[str]:
    """Reconciliation warnings for one extracted 1099-INT/1099-DIV."""
    warnings: List[str] = []
    if not 1999 <= fields.tax_year <= 2100:
        warnings.append(
            f"Tax year {fields.tax_year} looks out of range (expected 1999-2100)."
        )
    if not fields.payer.strip():
        warnings.append("Payer name is empty; verify the 1099 issuer.")
    if fields.form == "1099-INT" and (
        fields.interest_income is None and fields.federal_withheld is None
    ):
        warnings.append(
            "The 1099-INT carried neither interest income nor federal "
            "withheld — verify the extraction."
        )
    if fields.form == "1099-DIV" and (
        fields.ordinary_dividends is None
        and fields.qualified_dividends is None
        and fields.federal_withheld is None
    ):
        warnings.append(
            "The 1099-DIV carried no dividend or withholding money — "
            "verify the extraction."
        )
    if fields.qualified_dividends is not None and fields.ordinary_dividends is not None:
        if fields.qualified_dividends > fields.ordinary_dividends:
            warnings.append(
                "Qualified dividends exceed ordinary dividends — unusual; "
                "worth a quick review."
            )
    return warnings
def _duplicate_echo_warnings(fields: BankStatementFields) -> List[str]:
    """§12.7zw: flag a row that merely DUPLICATES an earlier row's economic
    event (the deterministic guard for a missed extraction echo).

    A statement that prints a detail sub-line under its parent transaction
    (the bare-"ACH" ghost shape — a line whose date + amount + description
    echo an already-listed line) is not a separate transaction. The schema's
    row description tells the LLM not to emit it; this guard catches the
    one that slips through so the review grid surfaces it instead of the
    commit importing it silently. Same date + same amount + same
    description = a suspicious echo; the FIRST occurrence is the transaction
    and later repeats warn.
    """
    warnings: List[str] = []
    seen: set[Tuple[str, str, str]] = set()
    for row in fields.rows[:MAX_BANK_ROWS]:
        label = row.description.strip() or row.date.strip() or "row"
        amount = process_csv_service._parse_amount(row.amount)
        amount_key = (
            format(amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), "f")
            if amount is not None
            else row.amount.strip()
        )
        key = (row.date.strip(), amount_key, row.description.strip())
        if key in seen:
            warnings.append(
                f"Row '{label}' duplicates an earlier row (same date, amount "
                "and description) — it may be a detail echo, not a separate "
                "transaction; verify before committing."
            )
        seen.add(key)
    return warnings


# ---------------------------------------------------------------------------
# Deterministic coercion of LLM output (untrusted input)
# ---------------------------------------------------------------------------
def _coerce_w2(fields: W2Fields) -> W2Fields:
    updates: Dict[str, Any] = {}
    for name in _W2_MONEY_FIELDS:
        value = getattr(fields, name)
        if value is not None:
            updates[name] = money(value, field=name)
    updates["employer"] = fields.employer.strip()
    updates["ein"] = fields.ein.strip()
    updates["state"] = fields.state.strip()
    return fields.model_copy(update=updates)


def _coerce_tax1099(fields: Tax1099Fields) -> Tax1099Fields:
    updates: Dict[str, Any] = {}
    for name in _TAX1099_MONEY_FIELDS:
        value = getattr(fields, name)
        if value is not None:
            updates[name] = money(value, field=name)
    updates["payer"] = fields.payer.strip()
    updates["tin"] = fields.tin.strip()
    return fields.model_copy(update=updates)

