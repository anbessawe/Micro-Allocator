"""Document extraction endpoints: preview, commit, history and delete."""

from __future__ import annotations

from typing import List

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from api.auth import require_user
from api.database import get_db
from api.models import MortgageStatement
from api.schemas import (
    DocumentCommitRequest,
    DocumentCommitResult,
    DocumentImportResponse,
    DocumentPreview,
    DocumentPreviewRequest,
    MortgageStatementResponse,
    MortgageSuggestionResponse,
    TaxDocumentResponse,
)
from api.services import documents as documents_service

router = APIRouter(prefix="/api/documents", tags=["documents"])


def _bad_request(exc: ValueError) -> HTTPException:
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@router.post("/preview", response_model=DocumentPreview)
def preview_document(
    payload: DocumentPreviewRequest,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> DocumentPreview:
    """Run the LLM extraction and return a review preview (no DB writes)."""
    raw = documents_service.decode_raw_base64(payload.raw_base64)
    try:
        return documents_service.preview_document(
            db,
            filename=payload.filename,
            content_type=payload.content_type,
            raw=raw,
            provided_text=payload.text,
            kind=payload.kind,
        )
    except ValueError as exc:
        raise _bad_request(exc) from exc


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
    """Re-validate and persist one confirmed document upload."""
    try:
        return documents_service.commit_document(db, payload)
    except ValueError as exc:
        raise _bad_request(exc) from exc


@router.get("", response_model=List[DocumentImportResponse])
def list_documents(
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> List[DocumentImportResponse]:
    """Audit/history rows for every committed document upload."""
    return [
        DocumentImportResponse.model_validate(row)
        for row in documents_service.list_documents(db)
    ]


@router.get("/tax-documents", response_model=List[TaxDocumentResponse])
def list_tax_documents(
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> List[TaxDocumentResponse]:
    """Committed W-2/1099 tax records, newest tax year first (Tax Center feed)."""
    return [
        TaxDocumentResponse.model_validate(row)
        for row in documents_service.list_tax_documents(db)
    ]


@router.get("/mortgage-statements", response_model=List[MortgageStatementResponse])
def list_mortgage_statements(
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> List[MortgageStatementResponse]:
    """Committed mortgage statements, newest first (Payments summary feed)."""
    return [
        MortgageStatementResponse.model_validate(row)
        for row in documents_service.list_mortgage_statements(db)
    ]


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
    suggestion = documents_service.mortgage_schedule_suggestion(db, statement)
    if suggestion is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="The statement has no total payment to seed a schedule from.",
        )
    return MortgageSuggestionResponse(**suggestion)


@router.delete("/{document_id}")
def delete_document(
    document_id: int,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> dict:
    """Delete the audit row (tax_documents / mortgage rows are kept)."""
    if not documents_service.delete_document(db, document_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Document not found"
        )
    return {"deleted": True}