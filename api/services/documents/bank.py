"""The bank-statement family: prompt, warnings, coerce, CSV bridge, account resolution, commit.

§12.7zzz12: MOVED from ``api/services/process_doc.py`` — the whole
bank kind: its prompt + ``bank_warnings`` + ``_coerce_bank``, the
bridge CSV + the ending-balance helpers, the account-group
resolution/creation chain, the commit accumulator +
``_commit_bank_group``/``_commit_bank`` and the ``process_bank``
dry run.
"""

from __future__ import annotations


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

def bank_prompt() -> str:
    """Extraction prompt for a bank statement (§12.7zw: the per-quirk
    suppressions moved into the schema's field descriptions — a row is an
    instance only when it carries its own economic event, so a summary
    block, a heading or a duplicate echo is never emitted. The prompt keeps
    the cross-cutting conventions only). §12.7zxe: the flat-shape contract
    rides here — a combined multi-account statement's two columns once
    tempted the model into a nested ``institution``/``statement`` shape
    with zero ``rows`` (the fail-safe validated an empty list); the
    explicit top-level-field sentence keeps it on the schema's shape."""
    return (
        "Extract the bank statement from the document as JSON matching the "
        "schema. Send every money value as a decimal string without "
        "currency symbols; use null when a field is absent. On a "
        "credit-card statement, purchases/charges are NEGATIVE amounts "
        "(money out) and payments/credits are POSITIVE, matching the "
        "schema's negative = debit convention even when the statement "
        "itself prints purchases unsigned/positive and payments negative "
        "(its \"Purchases and Adjustments\" / \"Payments and Other "
        "Credits\" totals show the raw statement sign convention). "
        "Emit EXACTLY the schema's top-level fields: \"account\" (the "
        "statement's account name or a combined label) and \"rows\" (a "
        "flat list of BankRow objects — date/description/amount/"
        "running_balance/account). Do NOT nest the transactions under "
        "accounts or sections.\n" + render_sections(BANK_MAP)
    )


def bank_warnings(fields: BankStatementFields) -> List[str]:
    """Reconciliation warnings for one extracted bank statement."""
    warnings: List[str] = []
    if len(fields.rows) > MAX_BANK_ROWS:
        warnings.append(
            f"Statement contained {len(fields.rows)} rows; only the first "
            f"{MAX_BANK_ROWS} are imported."
        )
    for row in fields.rows:
        label = row.description.strip() or row.date.strip() or "row"
        try:
            date.fromisoformat(row.date.strip())
        except (ValueError, AttributeError):
            warnings.append(f"Row '{label}': date '{row.date}' could not be parsed.")
        try:
            amount = process_csv_service._parse_amount(row.amount)
        except Exception:
            amount = None
        if amount is None:
            warnings.append(
                f"Row '{label}': amount '{row.amount}' could not be parsed."
            )
    warnings.extend(_duplicate_echo_warnings(fields))
    return warnings

def _coerce_bank(fields: BankStatementFields) -> BankStatementFields:
    rows = [
        row.model_copy(
            update={
                "date": row.date.strip(),
                "description": row.description.strip(),
                "amount": row.amount.strip(),
                "running_balance": row.running_balance.strip()
                if row.running_balance is not None
                else None,
                "account": row.account.strip(),
            }
        )
        for row in fields.rows
    ]
    return fields.model_copy(update={"account": fields.account.strip(), "rows": rows})

def _effective_row_account(row: BankRow, statement_account: str) -> str:
    """Account label that applies to one bank row.

    A combined multi-account statement labels each row with its own section
    heading; single-account statements leave ``row.account`` blank and fall
    back to the statement-level ``account``.
    """
    label = row.account.strip()
    return label if label else statement_account.strip()


def _bank_account_groups(
    fields: BankStatementFields,
) -> List[Tuple[str, List[Tuple[int, BankRow]]]]:
    """Group the (capped) rows by effective account label.

    Returns ``[(account, [(row_index, row), ...]), ...]`` in first-appearance
    order, where ``row_index`` is the row's position in ``fields.rows``. The
    preview bridge (:func:`_fields_payload`) and the commit
    (:func:`_commit_bank`) both iterate these groups, so the per-row
    duplicate flags always match what the commit will insert — the dedupe
    hash (``import_hash``) includes the account, and a combined statement
    commits each account as its own import batch.
    """
    groups: Dict[str, List[Tuple[int, BankRow]]] = {}
    statement_account = fields.account.strip()
    for index, row in enumerate(fields.rows[:MAX_BANK_ROWS]):
        account = _effective_row_account(row, statement_account)
        groups.setdefault(account, []).append((index, row))
    return list(groups.items())
def _parse_date(value: Optional[str]) -> Optional[date]:
    """Parse an ISO date string, degrading a bad value to ``None``."""
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _csv_quote(value: str) -> str:
    """Quote one CSV cell when it contains a comma, quote or newline."""
    if any(char in value for char in (",", '"', "\n")):
        return '"' + value.replace('"', '""') + '"'
    return value


def _bank_bridge_csv(rows: List[BankRow]) -> str:
    """Serialize bank-statement rows into the CSV the imports bridge parses.

    Shared by the preview path (:func:`_fields_payload`, which surfaces the
    bridge's per-row duplicate/error flags) and the commit path
    (:func:`_commit_bank`), so both always run the exact same rows through
    :func:`process_csv_service.preview_import`. The caller passes one effective-
    account group's rows (already capped at ``MAX_BANK_ROWS`` by
    :func:`_bank_account_groups`).

    The optional ``Category`` column (the user's per-row category choice in
    the review UI) rides the same bridge: a non-empty category arrives at
    the imports preview as a bank-provided category, which outranks the
    merchant rules and the sign fallback — so a per-row fix sticks. Empty
    keeps the old behavior (rules/fallback still suggest).
    """
    csv_lines = ["Date,Description,Amount,Category"]
    for row in rows:
        csv_lines.append(
            f"{_csv_quote(row.date)},{_csv_quote(row.description)},"
            f"{_csv_quote(row.amount)},{_csv_quote(row.category or '')}"
        )
    return "\n".join(csv_lines) + "\n"


def _resolve_group_account_ids(
    db: Session,
    fields: BankStatementFields,
    account_ids: Optional[List[int]],
    warnings: List[str],
) -> Dict[str, Optional[int]]:
    """Map each effective account label to its bound accounts row id (S1).

    ``account_ids`` (from the commit payload) aligns 1:1 with the account
    groups in first-appearance order. A missing/short list, a duplicate id
    or an unknown id degrades to ``None`` for that group (the rows stay
    unbound for the Banking-settings backfill) plus one warning — binding
    never fails a commit.
    """
    groups = [account for account, _group in _bank_account_groups(fields)]
    resolved: Dict[str, Optional[int]] = {}
    if account_ids is None:
        return {account: None for account in groups}
    seen: set[int] = set()
    for index, account in enumerate(groups):
        account_id: Optional[int] = None
        if index < len(account_ids):
            candidate = account_ids[index]
            if candidate in seen:
                warnings.append(
                    f"Account binding for '{account}' was skipped: account id "
                    f"{candidate} appears twice in account_ids."
                )
            elif db.get(Account, candidate) is None:
                warnings.append(
                    f"Account binding for '{account}' was skipped: account id "
                    f"{candidate} does not exist."
                )
            else:
                account_id = candidate
                seen.add(candidate)
        resolved[account] = account_id
    return resolved


def _account_spec_from_label(label: str) -> Optional[AccountSpec]:
    """Parse one statement account label into an :class:`AccountSpec` (D11).

    Thin wrapper over :func:`api.services.accounts.spec_from_label` — the
    parser itself lives in the accounts service (one home for the D11
    matching rules). ``None`` when the label carries no 4+ digit number.
    """
    from api.services import accounts as accounts_service

    return accounts_service.spec_from_label(label)


def _account_create_from_spec(spec: AccountSpec, notes: str) -> AccountCreate:
    """Build the create-account payload from a parsed :class:`AccountSpec`.

    §12.7zzz: delegates to the pipeline's identity stage
    (:func:`api.pipeline.identity._account_create_from_spec`) — the
    spec→payload mapping (the kind-aware asset default included) has ONE
    home. ``display_name`` carries through so the user's chosen name shows
    on transfers; ``notes`` marks how the account came to exist.
    """
    # §12.7zzz slice 4: the module-level ``pipeline_identity`` import
    # covers the call (the lazy import here was redundant).
    return pipeline_identity._account_create_from_spec(spec, notes)


def _create_from_spec(
    db: Session,
    spec: AccountSpec,
    warnings: List[str],
    accounts_service: Any,
) -> Optional[int]:
    """Create the account a commit spec names (the preview create-new flow).

    Returns the account's id, or ``None`` (the label falls back to the
    silent auto-create / stays unbound) when creation fails. An existing
    account whose normalized ``(institution, number)`` already matches the
    spec is reused — the create form's fingerprint, not a duplicate row.
    """
    number = accounts_service.normalize_account_number(spec.account_number)
    existing = accounts_service.find_account(db, spec.institution, number)
    if existing is not None:
        return int(existing.id)
    try:
        account = accounts_service.create_account(
            db,
            _account_create_from_spec(
                spec, "Created from the statement preview's create-new flow."
            ),
        )
    except ValueError as exc:
        warnings.append(f"Account creation for '{spec.label}' failed: {exc}")
        return None
    warnings.append(f"Created account '{spec.label}' from the preview's create-new flow.")
    return int(account.id)


def _auto_create_account(
    db: Session,
    label: str,
    warnings: List[str],
    accounts_service: Any,
) -> Optional[int]:
    """Silently create the account a statement label names (D11), fail-safe.

    §12.7zzz: delegates to the pipeline's identity stage
    (:func:`api.pipeline.identity.resolve_account`) — the resolve-or-create
    chain has ONE home shared with the CSV path's commit binding; the
    ``accounts_service`` parameter stays for the call sites' stability
    (the spine imports the accounts service lazily itself).

    Returns the new account's id, or ``None`` when the label carries no
    parsable spec (the rows stay unbound) or creation fails for any reason
    (one warning, never a failed commit). Existing-account resolution
    mirrors :func:`_match_account_labels` exactly: first by the label's
    4+ digit number, then by the whole label as the institution — so a
    label the preview already matched never duplicates.
    """
    account = pipeline_identity.resolve_account(
        db, label, notes=pipeline_identity.STATEMENT_IMPORT_NOTES, warnings=warnings
    )
    # §12.7zzz: the success/failure wording lives on the spine
    # (``resolve_account`` warns on a creation failure AND on a NEW
    # account's creation; a reused match never warns) — the commit's
    # confirmation panel reports it from the warnings list.
    return account.id if account is not None else None


class _BankCommitAccumulator:
    """Mutable counters for one ``_commit_bank`` run.

    ``commit_import`` runs with ``commit=False`` per account group, so the
    caller (``commit_document``) commits the imported transactions and the
    new ``DocumentImport`` audit row in one transaction — a failed audit
    insert rolls the whole thing back.
    """

    def __init__(self) -> None:
        self.imported = 0
        self.skipped_duplicates = 0
        self.batch_ids: List[int] = []
        self.fresh_legs: List[Transaction] = []


def _commit_bank_group(
    db: Session,
    account: str,
    account_id: Optional[int],
    commit_rows: List[ImportCommitRow],
    filename: str,
    target: _BankCommitAccumulator,
) -> None:
    """Feed one account group's rows through the imports commit bridge.

    Split out of :func:`_commit_bank` so the caller can tell whether this
    group actually inserted rows: a fully-duplicate group must NOT trigger
    the silent auto-create (its rows already exist under another commit).
    """
    result = process_csv_service.commit_import(
        db,
        ImportCommitRequest(
            account=account,
            account_id=account_id,
            filename=filename,
            rows=commit_rows,
            source=process_csv_service.STATEMENT_IMPORT_SOURCE,
        ),
        commit=False,
    )
    target.imported += result.imported
    target.skipped_duplicates += result.skipped_duplicates
    if result.batch_id is not None:
        target.batch_ids.append(result.batch_id)
    target.fresh_legs.extend(
        db.get(Transaction, transaction_id)
        for transaction_id in result.transaction_ids
    )


def _statement_balance(row: BankRow) -> Optional[Decimal]:
    """Parse one statement row's ``running_balance`` (slice A), or None.

    The statement's running-balance column is the only balance signal a
    bank statement carries; a blank or unparseable cell simply means this
    row contributes no balance (the caller keeps the last good one).
    """
    raw = (row.running_balance or "").strip()
    if not raw:
        return None
    try:
        return money(parse_decimal(raw, field="running_balance"), field="running_balance")
    except (ValueError, TypeError):
        return None


#: §12.7ze: the as-of date formats the ending-balance line can carry (BOA
#: prints "Ending balance on January 6, 2026 $2,532.23"; the LLM usually
#: normalizes to ISO, but the raw printed date is accepted too).
_ENDING_DATE_FORMATS = ("%Y-%m-%d", "%B %d, %Y", "%b %d, %Y")


def _ending_as_of_date(
    fields: BankStatementFields, group: List[Tuple[int, BankRow]]
) -> date:
    """The ending balance's as-of date: the field's date > last row date.

    The statement's ``ending_balance_date`` (when parseable) is the true
    as-of — BOA prints "Ending balance on January 6, 2026". When absent,
    the commit falls back to the last parseable row date (the existing
    behavior) so the balance still lands on a real date.
    """
    raw = (fields.ending_balance_date or "").strip()
    if raw:
        for fmt in _ENDING_DATE_FORMATS:
            try:
                return datetime.strptime(raw, fmt).date()
            except ValueError:
                continue
    return _statement_as_of_date(group)


def _parse_ending_balance(value: Optional[str]) -> Optional[Decimal]:
    """Parse the extracted ``ending_balance`` (§12.7ze), or None.

    Fail-safe per the AI contract: a blank/unparseable amount degrades to
    ``None`` (the commit keeps the running-balance path) rather than
    failing the whole extraction.
    """
    raw = (value or "").strip()
    if not raw:
        return None
    try:
        return money(parse_decimal(raw, field="ending_balance"), field="ending_balance")
    except (ValueError, TypeError):
        return None


def _latest_statement_balance(group: List[Tuple[int, BankRow]]) -> Optional[Decimal]:
    """The last non-blank ``running_balance`` in an account's row group.

    Statement rows are chronological, so the LAST parsed running balance is
    the statement's ending balance for that account — the balance the commit
    stores on the bound account. Returns None when no row carries one.
    """
    latest: Optional[Decimal] = None
    for _index, row in group:
        parsed = _statement_balance(row)
        if parsed is not None:
            latest = parsed
    return latest


def _statement_as_of_date(group: List[Tuple[int, BankRow]]) -> date:
    """The balance's as-of date: the last parseable row date, else today."""
    for _index, row in reversed(group):
        raw = (row.date or "").strip()
        if not raw:
            continue
        try:
            return date.fromisoformat(raw)
        except ValueError:
            continue
    return date.today()


def _store_account_balance(
    db: Session,
    account_id: int,
    balance: Decimal,
    as_of: date,
) -> None:
    """Persist one statement-derived balance onto its bound account (A).

    Only moves the stored balance FORWARD: a re-commit of an older statement
    (or a newer one whose date is older) never overwrites a more recent
    balance. ``balance_as_of`` comes from the statement's last row date when
    the rows carry parseable dates, else today.
    """
    account = db.get(Account, account_id)
    if account is None:
        return
    if account.balance is not None and account.balance_as_of is not None:
        if account.balance_as_of > as_of:
            return
    account.balance = money(balance, field="balance")
    account.balance_as_of = as_of
    account.updated_at = datetime.now(UTC)


def _commit_bank(
    db: Session,
    fields: BankStatementFields,
    filename: str,
    warnings: List[str],
    account_ids: Optional[List[int]] = None,
    account_specs: Optional[List[Optional[AccountSpec]]] = None,
) -> Tuple[int, int, List[int], List[CommittedAccountLabel]]:
    """Feed extracted bank rows through the CSV imports preview/commit path.

    Rows are committed per effective account label: a combined multi-account
    statement (e.g. a Navy Federal PDF carrying checking + savings) lands as
    one import batch per account, so the ledger, the dedupe hash and the
    import history never mix two accounts. Single-account statements are one
    group, exactly as before.

    S1 binding: ``account_ids`` aligns 1:1 with the account groups (see
    :func:`_resolve_group_account_ids`); each group's rows carry its bound
    account id, and unresolvable bindings leave the rows unbound.

    ``account_specs`` (the preview's create-new flow) aligns 1:1 with the
    groups too: a group whose spec is not null gets an account created from
    the spec (reusing an existing one when the normalized
    ``(institution, number)`` already exists) and bound — the user's name
    and number choice wins over the silent auto-create for that label.

    Silent auto-create (user decision, 2026-12-21): a group whose label
    matches NO existing account AND carries no spec gets one created from
    the label (:func:`_account_spec_from_label`) and bound immediately —
    the rows are never left unbound when a deterministic spec exists. A
    fully-duplicate group (zero inserted rows) never auto-creates. The
    created/bound rows come back as :class:`CommittedAccountLabel` for the
    confirmation panel.

    Returns ``(imported, skipped_duplicates, batch_ids, bound_accounts)``;
    the batch ids are empty when no rows were inserted.
    """
    from api.services import accounts as accounts_service

    accumulator = _BankCommitAccumulator()
    group_account_ids = _resolve_group_account_ids(db, fields, account_ids, warnings)
    transfer_names = process_csv_service._transfer_categories(db)
    # §12.7ze: the statement's own ending-balance summary line (BOA carries
    # the balance ONLY here — its rows have no running-balance column).
    # Single-account statements: one balance for the whole statement.
    # Combined multi-account statements carry no per-account summary, so
    # the field is skipped there (the per-row running balances still apply).
    statement_ending = _parse_ending_balance(fields.ending_balance)
    if statement_ending is not None and len(_bank_account_groups(fields)) > 1:
        statement_ending = None
    bound_accounts: List[CommittedAccountLabel] = []
    for index, (account, group) in enumerate(_bank_account_groups(fields)):
        group_rows = [row for _index, row in group]
        preview = process_csv_service.preview_import(
            db,
            ImportPreviewRequest(
                csv_text=_bank_bridge_csv(group_rows), account=account
            ),
        )
        commit_rows: List[ImportCommitRow] = []
        # §12.7zo: the review-selected source ids ride the bridge commit.
        # The bridge CSV's line numbers are stable — the header is line 1
        # and group row ``i`` (0-based) lands on line ``i + 2`` — and
        # ``_read_csv`` only skips all-empty rows (which never appear in
        # ``preview.rows``), so keying by ``row.line`` keeps every preview
        # row aligned with its own group row even when one is skipped.
        group_row_by_line = {
            line_number: row for line_number, row in enumerate(group_rows, start=2)
        }
        for row in preview.rows:
            if row.errors:
                warnings.append(
                    f"Row {row.line} ({row.description or row.date}) was not "
                    f"imported: {'; '.join(row.errors)}"
                )
                continue
            source_row = group_row_by_line.get(row.line)
            commit_rows.append(
                ImportCommitRow(
                    line=row.line,
                    date=row.date,
                    description=row.description,
                    amount=row.amount,
                    category=row.category or "Other Expenses",
                    subcategory="",
                    notes="",
                    # The commit validates the id against the sources table;
                    # an unmatched line simply rides unassigned.
                    source_id=source_row.source_id if source_row is not None else None,
                    # §12.7zp: the row-level re-link (Edit Selected dialog)
                    # wins over the group's binding — the plan pre-computed
                    # the row's bucket from it, and the commit stamps the
                    # same value (validated against the accounts table).
                    account_id=(
                        source_row.account_id
                        if source_row is not None
                        else None
                    ),
                    # §12.7zr: the row-level leg override (Edit Selected
                    # dialog) wins the stamped direction — the pairing math
                    # still runs; only this row's direction is the user's.
                    leg=source_row.leg if source_row is not None else None,
                    # §12.7zzz16: the row-level bucket override (the
                    # dialogs' Bucket select) — the bridge's commit rows
                    # carry it so the plan and the commit stamp the same
                    # user-chosen bucket.
                    bucket=source_row.bucket if source_row is not None else None,
                )
            )
        if not commit_rows:
            continue
        account_id = group_account_ids.get(account)
        spec = (
            account_specs[index]
            if account_specs is not None and index < len(account_specs)
            else None
        )
        if spec is not None:
            account_id = _create_from_spec(db, spec, warnings, accounts_service)
        if account_id is None:
            account_id = _auto_create_account(
                db, account, warnings, accounts_service
            )
        _commit_bank_group(
            db, account, account_id, commit_rows, filename, accumulator
        )
        # Slice A (§12.7l): store the statement's ending balance on the
        # bound account. The last row's running balance IS the statement's
        # ending balance; a fully-duplicate group (zero committed rows)
        # still carries the balance signal, so the store runs regardless.
        # §12.7ze: the extracted ``ending_balance`` summary field WINS over
        # the rows' running balances — BOA prints the balance only in the
        # summary, so its rows never carry one; the field's own date (when
        # parseable) is the as-of, else the last row's date.
        if account_id is not None:
            if statement_ending is not None:
                balance = statement_ending
                as_of = _ending_as_of_date(fields, group)
            else:
                balance = _latest_statement_balance(group)
                as_of = _statement_as_of_date(group)
            if balance is not None:
                _store_account_balance(db, account_id, balance, as_of)
        if account_id is not None:
            account_row = db.get(Account, account_id)
            if account_row is not None:
                bound_accounts.append(
                    CommittedAccountLabel(
                        label=account,
                        account=AccountResponse.model_validate(account_row),
                    )
                )
    # S2 cross-group pairing: a combined statement's transfer legs (e.g.
    # NFCU "Transfer From Shares" + "Transfer To Checking") land in
    # separate per-account commits, so pair the flushed legs here — the
    # caller's commit persists the Transfer rows with everything else.
    # §12.7zxh: the cross-account REPAIR — the per-group commits paired
    # greedily WITHIN each account; this pass makes the combined
    # statement's money move (savings outflow ↔ checking inflow) win the
    # key and leaves the displaced same-account leg unpaired for the
    # reconciliation section's auto-match.
    transfer_legs = [
        leg
        for leg in accumulator.fresh_legs
        if leg is not None and leg.category in transfer_names
    ]
    if transfer_legs:
        # §12.7zzz slice 4: the pairing stage's driver lives in the spine
        # (``api/pipeline/pair``) — the same home as the algorithm.
        pipeline_pair.pair_legs(db, transfer_legs, cross_account=True)
    return (
        accumulator.imported,
        accumulator.skipped_duplicates,
        accumulator.batch_ids,
        bound_accounts,
    )

def process_bank(
    db: Session, payload: DocumentCommitRequest
) -> ImportProcessResponse:
    """§12.7zp: the bank statement's processing dry run — no DB writes.

    The statement analogue of :func:`api.services.process_csv.process_import`:
    the review UI sends a bank statement to processing and gets back every
    row's FINAL shape (resolved category, bucket, account, transfer legs)
    before committing. The derivation chain mirrors ``_commit_bank`` so the
    processed grid shows exactly what the commit will do:

    - the edited ``fields`` validate through the SAME
      :func:`_validate_edited_fields` chain (missing/bad keys →
      ``EditedFieldsError``, a 422 at the router);
    - rows group by effective account label (``_bank_account_groups``);
      per-row ``category`` choices ride the bridge CSV exactly like the
      commit path, so a review-selected category outranks the rules;
    - each group's rows go through the imports bridge (``_bank_bridge_csv``
      → ``process_import``) with the group's effective account as the
      request-level bind — the SAME bridge ``_commit_bank`` runs, so the
      per-row category choices resolve exactly as the commit resolves them;
    - the plan rows merge back at their original statement row indexes, so
      the processed grid keeps the statement's own row order;
    - §12.7zv: the LAST group's plan call carries the enrichment gate
      (``enrich``) so the response carries the statement's validated
      suggestions + fail-safe error; earlier groups plan only.
    """
    if payload.fields is None:
        raise EditedFieldsError(
            "Invalid edited fields: the process payload carries no fields."
        )
    # §12.7zzz12: lazy — ``core`` imports this module (the commit
    # dispatch), so a module-level back-import would cycle.
    from api.services.documents.core import _validate_edited_fields

    fields_model, field_warnings = _validate_edited_fields(
        payload.kind, payload.fields
    )
    assert isinstance(fields_model, BankStatementFields)
    warnings: List[str] = list(field_warnings)

    # S1 binding (same as the commit): the statement's account labels map
    # to bound accounts row-by-row — the request-level bind for every
    # group. The row-level re-link (``BankRow.account_id``) wins over the
    # group bind per row.
    group_account_ids = _resolve_group_account_ids(
        db, fields_model, payload.account_ids, warnings
    )
    transfer_names = process_csv_service._transfer_categories(db)

    planned_rows: List[ProcessedRow] = []
    importable = 0
    duplicates = 0
    # Cross-group transfer pairing: a combined statement splits its legs
    # into separate per-account plans, so the commit pairs them AFTER the
    # per-group commits (``pair_legs``). Mirror that here — collect every
    # group's planned transfer legs (with their statement row keys AND
    # the group's account identity) and re-pair the same
    # ``(date, abs(amount))`` keys across groups.
    legs: List[Tuple[ProcessedRow, Decimal, int, object]] = []
    groups = _bank_account_groups(fields_model)
    # §12.7zv: the enrichment half rides the LAST group's plan call — the
    # merged suggestions stay the single source (the inner calls with
    # ``enrich=False`` return empty fields and merge nothing).
    suggestions: List[AiCategorySuggestion] = []
    suggest_error = ""
    for index, (account, group) in enumerate(groups):
        group_rows = [row for _index, row in group]
        # The same bridge CSV + account the commit's bridge runs. The
        # bridge's line numbers are per-GROUP (its CSV header is line 1),
        # so they collide across groups; each planned row is keyed by the
        # statement-level row index instead (``group``'s index, 0-based,
        # over ``fields.rows``).
        bridge = process_csv_service.preview_import(
            db,
            ImportPreviewRequest(
                csv_text=_bank_bridge_csv(group_rows), account=account
            ),
        )
        # §12.7zo: the review-selected source ids ride the plan exactly
        # like the commit's bridge — keyed by the group CSV's line number
        # (the header is line 1, group row ``i`` lands on line ``i + 2``)
        # so every preview row finds its own group row's source.
        group_row_by_line = {
            line_number: row for line_number, row in enumerate(group_rows, start=2)
        }
        # Rows the bridge rejected (an unparseable date/amount) still ride
        # the plan as error-only rows: the commit would skip them, and the
        # processed grid must show them with their error. They bypass the
        # plan call (their cells fail ``ProcessedInputRow``'s own date/
        # amount validation), so build their planned rows directly.
        clean_rows = [
            ProcessedInputRow(
                line=preview_row.line,
                date=preview_row.date,
                description=preview_row.description,
                amount=preview_row.amount,
                # The review-selected category wins; the bridge's own
                # suggestion applies when the row carries none.
                category=preview_row.category or "Other Expenses",
                category_source=preview_row.category_source,
                source_id=(
                    group_row_by_line[preview_row.line].source_id
                    if preview_row.line in group_row_by_line
                    else None
                ),
                # §12.7zp: the Edit-Selected dialog's re-link rides the plan
                # (and the commit) — the row's bucket derives from it.
                account_id=(
                    group_row_by_line[preview_row.line].account_id
                    if preview_row.line in group_row_by_line
                    else None
                ),
                # §12.7zr: the row-level leg override rides the plan.
                leg=(
                    group_row_by_line[preview_row.line].leg
                    if preview_row.line in group_row_by_line
                    else None
                ),
            )
            for preview_row in bridge.rows
            if not preview_row.errors
        ]
        response = process_csv_service.process_import(
            db,
            ImportProcessRequest(
                account=account,
                # The S1 group bind (the commit's request-level bind for
                # this group); the row-level re-link wins over it.
                account_id=group_account_ids.get(account),
                rows=clean_rows,
                # §12.7zv: exactly ONE group's plan call carries the
                # enrichment gate — the last group. Each earlier group's
                # call plans only (the inner call merges nothing), so the
                # merged suggestions below stay the single source and the
                # gate runs once for the whole statement.
                enrich=(payload.enrich and index == len(groups) - 1),
            ),
        )
        if response.suggestions or response.suggest_error:
            suggestions = response.suggestions
            suggest_error = response.suggest_error
        planned_by_line: Dict[int, ProcessedRow] = {
            planned.line: planned for planned in response.rows
        }
        for preview_row in bridge.rows:
            statement_index = _group_row_index(group, preview_row.line)
            statement_line = statement_index + 2
            if preview_row.errors:
                # The row the commit would skip — the plan carries its
                # bridge error so the review grid shows it.
                planned_rows.append(
                    ProcessedRow(
                        line=statement_line,
                        date=preview_row.date,
                        description=preview_row.description,
                        amount=preview_row.amount,
                        category=preview_row.category,
                        category_source=preview_row.category_source,
                        bucket=None,
                        account_id=None,
                        account=None,
                        source_id=(
                            group_row_by_line[preview_row.line].source_id
                            if preview_row.line in group_row_by_line
                            else None
                        ),
                        leg=None,
                        leg_partner_line=None,
                        duplicate=False,
                        errors=list(preview_row.errors),
                    )
                )
                continue
            planned = planned_by_line[preview_row.line]
            # Re-stamp the plan row's line to the statement-level index —
            # the bridge's per-group lines collide across groups, and the
            # processed grid keys rows by this line. The line is
            # 1-based over the STATEMENT's rows (row 0 → line 2, matching
            # the preview convention: line 1 = the header).
            planned.line = statement_line
            planned_rows.append(planned)
            if not planned.errors and not planned.duplicate:
                importable += 1
            if planned.duplicate:
                duplicates += 1
            # EVERY transfer-category leg rides the cross-group pairing —
            # a single-account statement's legs are already paired within
            # the group's plan ("outflow"/"inflow"), and a combined
            # statement's legs split across the per-group plans stay
            # unpaired until this cross-group pass pairs them. The
            # account identity (§12.7zxh) is the row's resolved account
            # when bound, else the group's own label — the cross-account
            # preference needs SOMETHING that tells the two groups' legs
            # apart while the dry run is still unbound. A DUPLICATE leg
            # stays out (the commit skips the row — its counterpart
            # already carries the pair — so its leg never rides the
            # pairing).
            if planned.category in transfer_names and not planned.duplicate:
                legs.append(
                    (
                        planned,
                        parse_decimal(planned.amount, field="amount"),
                        statement_index,
                        planned.account_id if planned.account_id is not None else account,
                    )
                )
    # §12.7zxh: the cross-account REPAIR — mirrors the commit's
    # ``pair_legs(cross_account=True)``. The per-group plans paired
    # greedily WITHIN each account; this statement-level pass re-pairs
    # every multi-member ``(date, abs(amount))`` key so the combined
    # statement's money move (savings outflow ↔ checking inflow) wins
    # the key and the displaced same-account leg stays unpaired (the
    # neutral "transfer" stamp, its true counterpart landing on another
    # statement for the reconciliation section's auto-match).
    grouped: Dict[
        Tuple[date, Decimal], List[Tuple[ProcessedRow, Decimal, int, object]]
    ] = {}
    for planned, amount, statement_index, identity in legs:
        grouped.setdefault((planned.date, abs(amount)), []).append(
            # The partner line is the STATEMENT-level line (row 0 → line
            # 2), matching the plan rows' own re-stamped lines.
            (planned, amount, statement_index + 2, identity)
        )
    transfers_created = 0
    for (_day, _amount), members in grouped.items():
        if len(members) < 2:
            continue
        # §12.7zzz slice 4: the plan→stamp core lives in the pairing
        # stage (``pipeline_pair.stamp_cross_account``) — shared with
        # the preview bridge's re-pair so the two can never drift.
        transfers_created += pipeline_pair.stamp_cross_account(
            [member[0] for member in members],
            members,
            transfer_names,
            amount_of=lambda member: member[1],
            identity_of=lambda member: member[3],
            line_of=lambda member: member[2],
        )
    return ImportProcessResponse(
        rows=planned_rows,
        importable=importable,
        duplicates=duplicates,
        transfers_created=transfers_created,
        warnings=warnings,
        suggestions=suggestions,
        suggest_error=suggest_error,
    )

def _group_row_index(group: List[Tuple[int, BankRow]], bridge_line: int) -> int:
    """The statement-level row index of one bridged group row.

    The bridge CSV's line numbers are per-group (the header is line 1), so
    the group CSV's line ``n`` maps to the group member at
    ``group[n - 2]`` — the member's own index over ``fields.rows``. A line
    outside the group's range degrades to the row's own position (the
    fail-safe keeps the merge deterministic).
    """
    offset = bridge_line - 2
    if 0 <= offset < len(group):
        return int(group[offset][0])
    return int(group[0][0]) if group else 0

