"""CSV bank import endpoints: preview, commit and merchant rules."""

from __future__ import annotations

from typing import List

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from api.auth import require_user
from api.database import get_db
from api.routers._errors import bad_request
from api.schemas import (
    AiCategorySuggestionRequest,
    AiCategorySuggestionResponse,
    BankCategoryAlias,
    BankCategoryAliasCreate,
    CategorySuggestionAcceptRequest,
    CategorySuggestionAcceptResult,
    ImportAliasesResponse,
    ImportBatchPurgeResult,
    ImportBatchRevertResponse,
    ImportBatchResponse,
    ImportCommitRequest,
    ImportCommitResult,
    ImportPreviewRequest,
    ImportPreviewResponse,
    ImportProcessRequest,
    ImportProcessResponse,
    MerchantRuleCreate,
    MerchantRuleResponse,
    MerchantRuleUpdate,
    RerunRuleEngineResult,
)
from api.services import process_csv as process_csv_service
from api.models import MerchantRule

router = APIRouter(prefix="/api/imports", tags=["imports"])


def _aliases_response(entries: List[dict]) -> ImportAliasesResponse:
    return ImportAliasesResponse(
        aliases=[BankCategoryAlias.model_validate(entry) for entry in entries]
    )


@router.post("/preview", response_model=ImportPreviewResponse)
def preview_import(
    payload: ImportPreviewRequest,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> ImportPreviewResponse:
    """Parse a statement CSV into reviewed rows with categories and dup flags."""
    try:
        return process_csv_service.preview_import(db, payload)
    except ValueError as exc:
        raise bad_request(exc) from exc


@router.post(
    "/commit",
    response_model=ImportCommitResult,
    status_code=status.HTTP_201_CREATED,
)
def commit_import(
    payload: ImportCommitRequest,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> ImportCommitResult:
    """Insert approved statement rows in one transaction, skipping duplicates."""
    try:
        return process_csv_service.commit_import(db, payload)
    except ValueError as exc:
        raise bad_request(exc) from exc


@router.post("/process", response_model=ImportProcessResponse)
def process_import(
    payload: ImportProcessRequest,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> ImportProcessResponse:
    """§12.7zp: the dry-run plan — every derivation the commit applies.

    The processed review step: the same sign validation, dedupe, bucket
    derivation and transfer pairing as the commit, returned per row
    WITHOUT inserting anything. The commit that follows consumes the same
    plan, so what the processed grid shows is exactly what lands.
    """
    try:
        return process_csv_service.process_import(db, payload)
    except ValueError as exc:
        raise bad_request(exc) from exc


@router.get("/batches", response_model=List[ImportBatchResponse])
def list_import_batches(
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> List[ImportBatchResponse]:
    """Import history (CSV + statement commits), newest first.

    Each row carries its ``unbound_count`` so the Banking-settings
    bind-batch card can offer a bulk bind for the still-unbound rows.
    """
    unbound = process_csv_service.unbound_counts_by_batch(db)
    return [
        ImportBatchResponse(
            **{
                **ImportBatchResponse.model_validate(batch).model_dump(),
                "unbound_count": unbound.get(batch.id, 0),
            }
        )
        for batch in process_csv_service.list_import_batches(db)
    ]


@router.post("/batches/purge", response_model=ImportBatchPurgeResult)
def purge_reverted_batches(
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> ImportBatchPurgeResult:
    """Remove every reverted batch row from the import history.

    409 when there is nothing to purge (no reverted batches). Active
    batches are untouched.
    """
    purged = process_csv_service.purge_reverted_batches(db)
    if purged == 0:
        raise bad_request("No reverted batches to remove")
    return ImportBatchPurgeResult(purged=purged)


@router.post("/batches/{batch_id}/revert", response_model=ImportBatchRevertResponse)
def revert_import_batch(
    batch_id: int,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> ImportBatchRevertResponse:
    """Delete one batch's transactions; the file can then re-import cleanly.

    404 when the batch is missing; 400 when it was already reverted.
    """
    try:
        reverted = process_csv_service.revert_import_batch(db, batch_id)
    except ValueError as exc:
        if str(exc) == "Import batch not found":
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
            ) from exc
        raise bad_request(exc) from exc
    return ImportBatchRevertResponse(batch_id=batch_id, reverted=reverted)


@router.get("/rules", response_model=List[MerchantRuleResponse])
def list_rules(
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> List[MerchantRuleResponse]:
    return [
        MerchantRuleResponse.model_validate(rule)
        for rule in process_csv_service.list_rules(db)
    ]


@router.post(
    "/rules",
    response_model=MerchantRuleResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_rule(
    payload: MerchantRuleCreate,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> MerchantRuleResponse:
    try:
        rule = process_csv_service.create_rule(db, payload)
    except process_csv_service.RuleConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc
    except ValueError as exc:
        raise bad_request(exc) from exc
    return MerchantRuleResponse.model_validate(rule)


@router.put("/rules/{rule_id}", response_model=MerchantRuleResponse)
def update_rule(
    rule_id: int,
    payload: MerchantRuleUpdate,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> MerchantRuleResponse:
    try:
        rule = process_csv_service.update_rule(db, rule_id, payload)
    except process_csv_service.RuleConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc
    except ValueError as exc:
        raise bad_request(exc) from exc
    if rule is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Merchant rule not found"
        )
    return MerchantRuleResponse.model_validate(rule)


@router.delete("/rules/{rule_id}")
def delete_rule(
    rule_id: int,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> dict:
    if not process_csv_service.delete_rule(db, rule_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Merchant rule not found"
        )
    return {"deleted": True}


@router.post("/rules/rerun", response_model=RerunRuleEngineResult)
def rerun_rules(
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> RerunRuleEngineResult:
    """Re-apply the merchant-rule engine to every existing transaction (§12.7y).

    The Banking-settings action: after the rule set changes (new seeded
    families, an edited/created rule, a new category), existing rows
    re-categorize without re-importing the statements. Rows carry a
    deliberate manual/override/fallback category keep it — the engine
    only asserts rule matches (plus re-tagging rows whose category was
    deleted).
    """
    return process_csv_service.rerun_rule_engine(db)


@router.post("/rules/suggest", response_model=AiCategorySuggestionResponse)
def suggest_category_rules(
    payload: AiCategorySuggestionRequest,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> AiCategorySuggestionResponse:
    """Propose category + merchant-rule pairings for unruled rows (§12.7y-next).

    The AI-proposes half of the approval flow: the preview's UNRULED
    description families (no rule/alias/label/transfer claimed them) go to
    the omlx category gate, which proposes a rule pattern + category per
    family. Every proposal is validated against the descriptions and the
    category set before surfacing; a gate failure returns an empty list
    with the fail-safe error (the UI degrades to the manual path).
    """
    return process_csv_service.propose_category_suggestion(db, payload)


@router.post(
    "/rules/suggestions/accept",
    response_model=CategorySuggestionAcceptResult,
    status_code=status.HTTP_201_CREATED,
)
def accept_category_suggestion(
    payload: CategorySuggestionAcceptRequest,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> CategorySuggestionAcceptResult:
    """Seed one approved proposal: the category (optional) + the rule (§12.7y-next).

    The approve half: creates the category first when it is new (idempotent
    on a duplicate name), then seeds the rule (a duplicate pattern is not
    an error), then re-runs the engine with that rule only — rows sitting
    in a catchall that the new rule claims are re-categorized.
    """
    try:
        return process_csv_service.accept_category_suggestion(db, payload)
    except ValueError as exc:
        raise bad_request(exc) from exc


@router.post("/rules/rerun/{rule_id}", response_model=RerunRuleEngineResult)
def rerun_rule(
    rule_id: int,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> RerunRuleEngineResult:
    """Re-apply ONE rule's pattern to every existing transaction (§12.7y).

    The per-rule variant: only rows whose description contains the rule's
    pattern are considered, so a single edited rule can be applied without
    touching the rest of the ledger.
    """
    if db.get(MerchantRule, rule_id) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Merchant rule not found"
        )
    return process_csv_service.rerun_rule_engine(db, only_rule_id=rule_id)


@router.get("/aliases", response_model=ImportAliasesResponse)
def list_aliases(
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> ImportAliasesResponse:
    """Persisted bank-category mappings, sorted by bank category."""
    return _aliases_response(process_csv_service.list_category_aliases(db))


@router.post("/aliases", response_model=ImportAliasesResponse)
def create_alias(
    payload: BankCategoryAliasCreate,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> ImportAliasesResponse:
    """Upsert one bank-label → category alias and return the full list.

    400 when either side is blank or the target category does not exist.
    """
    try:
        entries = process_csv_service.set_category_alias(
            db, payload.bank_category, payload.category
        )
    except ValueError as exc:
        raise bad_request(exc) from exc
    return _aliases_response(entries)


@router.delete("/aliases/{key}")
def delete_alias(
    key: str,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> dict:
    """Remove one alias by key; 404 when the alias is missing."""
    if not process_csv_service.delete_category_alias(db, key):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Bank category alias not found",
        )
    return {"deleted": True}
