"""Document extraction endpoints: preview, commit, history and delete."""

from __future__ import annotations

from typing import List, Optional

from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from api.auth import require_user
from api.database import get_db, parse_decimal
from api.models import (
    MortgageStatement,
)
from api.routers._errors import bad_request
from api.schemas import (
    DocumentCommitRequest,
    DocumentCommitResult,
    DocumentDuplicateInfo,
    DocumentImportResponse,
    DocumentPreview,
    DocumentPreviewRequest,
    ImportProcessResponse,
    MatchLabelRequest,
    MatchLabelResponse,
    MortgageActivityResponse,
    MortgagePaymentResponse,
    MortgagePlannerResponse,
    MortgageStatementResponse,
    MortgageSuggestionResponse,
    TaxDocumentResponse,
)
from api.services import process_doc as process_doc_service

router = APIRouter(prefix="/api/documents", tags=["documents"])


@router.post("/preview", response_model=DocumentPreview)
def preview_document(
    payload: DocumentPreviewRequest,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> DocumentPreview:
    """Run the LLM extraction and return a review preview (no DB writes)."""
    raw = process_doc_service.decode_raw_base64(payload.raw_base64)
    try:
        return process_doc_service.preview_document(
            db,
            filename=payload.filename,
            content_type=payload.content_type,
            raw=raw,
            provided_text=payload.text,
            kind=payload.kind,
        )
    except ValueError as exc:
        raise bad_request(exc) from exc


@router.post("/match-label", response_model=MatchLabelResponse)
def match_label(
    payload: MatchLabelRequest,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> MatchLabelResponse:
    """§12.7zzz22 (slice 22): the edited-label re-resolution (NO LLM).

    The review UI posts an edited bank-statement account label here and
    receives the existing-account match the deterministic chain resolves
    (or null when nothing matches) — the same chain the preview's batch
    match runs, so an edited label re-resolves exactly like an extracted
    one would without paying for a re-extraction.
    """
    return MatchLabelResponse(
        account=process_doc_service.match_label(db, payload.label)
    )


@router.post("/duplicate-check", response_model=DocumentDuplicateInfo)
def duplicate_check(
    payload: DocumentPreviewRequest,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> DocumentDuplicateInfo:
    """§12.7zxc: the fingerprint-only duplicate check (NO LLM extraction).

    The UI asks this BEFORE the preview: a duplicate answer surfaces the
    "extract anyway?" ask; "keep" re-runs ``POST /preview`` (extraction
    included), "discard" drops the item — so a discarded duplicate never
    pays for the extraction.
    """
    raw = process_doc_service.decode_raw_base64(payload.raw_base64)
    try:
        return process_doc_service.duplicate_check(
            db,
            filename=payload.filename,
            content_type=payload.content_type,
            raw=raw,
            provided_text=payload.text,
            kind=payload.kind,
        )
    except ValueError as exc:
        raise bad_request(exc) from exc


@router.post(
    "/commit",
    response_model=DocumentCommitResult,
    status_code=status.HTTP_201_CREATED,
)
def commit_document(
    payload: DocumentCommitRequest,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> DocumentCommitResult:
    """Re-validate and persist one confirmed document upload.

    ``payload.fields`` (optional, §11.5a) carries the user-edited fields
    object; invalid edited fields map to 422, pipeline errors to 400.
    """
    try:
        return process_doc_service.commit_document(db, payload)
    except process_doc_service.EditedFieldsError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    except ValueError as exc:
        raise bad_request(exc) from exc


@router.post("/process", response_model=ImportProcessResponse)
def process_document(
    payload: DocumentCommitRequest,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> ImportProcessResponse:
    """§12.7zp: the bank statement's processing dry run — no DB writes.

    The statement analogue of ``POST /api/imports/process``: the edited
    ``fields`` re-validate through the commit chain, every row's plan
    (resolved category, bucket, account, transfer legs) comes back WITHOUT
    inserting anything, so the processed review grid shows exactly what
    the commit will do. Missing/invalid fields map to 422, the same as
    the commit path.
    """
    try:
        return process_doc_service.process_bank(db, payload)
    except process_doc_service.EditedFieldsError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    except ValueError as exc:
        raise bad_request(exc) from exc


@router.get("", response_model=List[DocumentImportResponse])
def list_documents(
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> List[DocumentImportResponse]:
    """Audit/history rows for every committed document upload."""
    return [
        DocumentImportResponse.model_validate(row)
        for row in process_doc_service.list_documents(db)
    ]


@router.get("/tax-documents", response_model=List[TaxDocumentResponse])
def list_tax_documents(
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> List[TaxDocumentResponse]:
    """Committed W-2/1099 tax records, newest tax year first (Tax Center feed)."""
    return [
        TaxDocumentResponse.model_validate(row)
        for row in process_doc_service.list_tax_documents(db)
    ]


@router.get("/mortgage-statements", response_model=List[MortgageStatementResponse])
def list_mortgage_statements(
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> List[MortgageStatementResponse]:
    """Committed mortgage statements, newest first (Payments summary feed).

    §slice A: each response also carries the statement's ``payments``
    (the ``mortgage_statement_payments`` children, statement order) —
    §12.7zzz11 the models carry the ORM relationship
    (``MortgageStatement.payments``), so the children ride the parent's
    own query (the per-statement N+1 is gone).
    §12.7zxn adds the ``activity`` children (the
    ``mortgage_statement_activities`` lines, same contract).
    """
    responses: List[MortgageStatementResponse] = []
    for row in process_doc_service.list_mortgage_statements(db):
        response = MortgageStatementResponse.model_validate(row)
        response.payments = [
            MortgagePaymentResponse.model_validate(child) for child in row.payments
        ]
        response.activity = [
            MortgageActivityResponse.model_validate(child) for child in row.activity
        ]
        responses.append(response)
    return responses


@router.delete("/mortgage-statements/{statement_id}")
def delete_mortgage_statement_route(
    statement_id: int,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> dict:
    """§12.7zg: delete one mortgage statement row (the table was
    insert-only — the audit-row delete kept it alive forever). 404 when
    the statement is missing."""
    if not process_doc_service.delete_mortgage_statement(db, statement_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Mortgage statement not found",
        )
    return {"deleted": True}


@router.get(
    "/mortgage-statements/{statement_id}/schedule-suggestion",
    response_model=MortgageSuggestionResponse,
)
def mortgage_schedule_suggestion_route(
    statement_id: int,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> MortgageSuggestionResponse:
    """Suggested recurring-schedule payload for one mortgage statement.

    404 when the statement is missing; 422 when it has no schedulable
    amount (``total_payment`` missing or non-positive).
    """
    statement = db.get(MortgageStatement, statement_id)
    if statement is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Mortgage statement not found"
        )
    suggestion = process_doc_service.mortgage_schedule_suggestion(db, statement)
    if suggestion is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="The statement has no total payment to seed a schedule from.",
        )
    return MortgageSuggestionResponse(**suggestion)


@router.get(
    "/payments/mortgage-planner", response_model=MortgagePlannerResponse
)
def mortgage_planner(
    statement_id: int,
    extra_principal: Optional[str] = Query(default=None),
    months: int = Query(default=360, ge=1, le=600),
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> MortgagePlannerResponse:
    """
    §11.9: deterministic month-by-month amortization of one committed
    mortgage statement, with an optional extra-principal what-if.

    404 when the statement is missing; 400 when the statement lacks a
    positive balance/payment or a rate, or ``extra_principal`` is invalid.
    """
    statement = db.get(MortgageStatement, statement_id)
    if statement is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Mortgage statement not found"
        )
    extra = Decimal("0.00")
    if extra_principal is not None and extra_principal.strip() != "":
        try:
            extra = parse_decimal(extra_principal, field="extra_principal")
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="extra_principal must be a decimal string.",
            ) from exc
    try:
        plan = process_doc_service.mortgage_payoff_plan(
            statement, extra_principal=extra, months=months
        )
    except ValueError as exc:
        raise bad_request(exc) from exc
    data = MortgagePlannerResponse.model_validate(plan)
    # The service returns the ORM statement; the response schema reads it
    # via from_attributes.
    return data.model_copy(update={"statement": plan["statement"]})


@router.delete("/{document_id}")
def delete_document(
    document_id: int,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> dict:
    """Delete the audit row (tax_documents / mortgage rows are kept)."""
    if not process_doc_service.delete_document(db, document_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Document not found"
        )
    return {"deleted": True}
