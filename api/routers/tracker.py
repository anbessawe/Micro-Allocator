"""Financial tracker endpoints."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from api.auth import require_user
from api.database import get_db
from api.models import Transaction
from api.schemas import (
    CategoryCreate,
    CategoryDeleteRequest,
    CategoryResponse,
    IncomeAllocationEntry,
    IncomeAllocationResponse,
    MonthlyReportResponse,
    RecurringEntryCreate,
    RecurringEntryResponse,
    RecurringEntryUpdate,
    RecurringSuggestion,
    RecurringSuggestionsResponse,
    TrackerSummaryResponse,
    TransactionCreate,
    TransactionResponse,
    TransactionUpdate,
)
from api.schemas import RecategorizeRequest, RecategorizeResponse
from api.services import tracker as tracker_service

router = APIRouter(prefix="/api/tracker", tags=["tracker"])


def _category_response(category: object, usage_count: int) -> CategoryResponse:
    """Validate a category model into its response with usage attached.

    ``CategoryResponse`` uses ``from_attributes=True``; the
    ``usage_count`` is not a model attribute, so it is set on the validated
    response before serialization.
    """
    response = CategoryResponse.model_validate(category)
    response.usage_count = usage_count
    return response


@router.get("/categories", response_model=List[CategoryResponse])
def get_categories(
    db: Session = Depends(get_db), _user: str = Depends(require_user)
) -> List[CategoryResponse]:
    entries = tracker_service.category_usage_counts(db)
    return [
        _category_response(entry["category"], entry["usage_count"])
        for entry in entries
    ]


@router.post(
    "/categories",
    response_model=CategoryResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_category(
    payload: CategoryCreate,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> CategoryResponse:
    """Create a new category (the import mapping panel's "create" action).

    409 when the name collides with an existing category under the
    trimmed/collapsed/lowercased equality; 400 on a blank name.
    """
    try:
        category = tracker_service.create_category(db, payload)
    except tracker_service.CategoryConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    return CategoryResponse.model_validate(category)


@router.delete("/categories/{category_id}")
def delete_category(
    category_id: int,
    payload: Optional[CategoryDeleteRequest] = None,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> dict:
    """Delete a category, moving its rows to the replacement target.

    A missing body (or a null one) means no replacement — the rows move to
    "Uncategorized". 404 for an unknown id; 400 when the replacement
    collides with the deleted category itself or with another existing
    category.
    """
    replacement = payload.replacement if payload is not None else None
    try:
        deleted, moved, replacement_name = tracker_service.delete_category(
            db, category_id, replacement
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Category not found"
        )
    return {"deleted": True, "moved": moved, "replacement": replacement_name}


@router.get("/transactions", response_model=List[TransactionResponse])
def get_transactions(
    start: Optional[datetime] = None,
    end: Optional[datetime] = None,
    category: Optional[str] = None,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> List[TransactionResponse]:
    try:
        rows = tracker_service.list_transactions(db, start, end, category)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    return [TransactionResponse.model_validate(row) for row in rows]


@router.post(
    "/transactions",
    response_model=TransactionResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_transaction(
    payload: TransactionCreate,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> TransactionResponse:
    try:
        transaction = tracker_service.create_transaction(db, payload)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    return TransactionResponse.model_validate(transaction)


@router.put(
    "/transactions/recategorize",
    response_model=RecategorizeResponse,
)
def recategorize_transactions(
    payload: RecategorizeRequest,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> RecategorizeResponse:
    """Bulk-move every transaction in one category to another.

    The walkthrough fix path: mis-filed rows (e.g. the NFCU card payment
    landing in Other Expenses) get re-tagged in place instead of
    re-imported. ``source`` must be non-empty; ``target`` must exist.
    """
    try:
        count = tracker_service.recategorize_transactions(
            db, payload.source, payload.target, payload.description_contains
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    return RecategorizeResponse(
        categorized=count,
        message=(
            f"{count} transaction{'s' if count != 1 else ''} moved from "
            f"{payload.source} to {payload.target}"
        ),
    )


@router.put(
    "/transactions/{transaction_id}",
    response_model=TransactionResponse,
)
def update_transaction(
    transaction_id: int,
    payload: TransactionUpdate,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> TransactionResponse:
    """Edit one transaction in place (category, amount, notes, ...).

    404 for an unknown id; 400 on a validation failure (sign/category
    mismatch, unknown category, zero amount).
    """
    try:
        transaction = tracker_service.update_transaction(db, transaction_id, payload)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    if transaction is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Transaction not found",
        )
    return TransactionResponse.model_validate(transaction)


@router.delete("/transactions/{transaction_id}")
def delete_transaction(
    transaction_id: int,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> dict:
    if not tracker_service.delete_transaction(db, transaction_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Transaction not found",
        )
    return {"deleted": True}


@router.put("/transactions/{transaction_id}/allocations")
def replace_transaction_allocations(
    transaction_id: int,
    payload: List[IncomeAllocationEntry],
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> List[IncomeAllocationResponse]:
    """Replace one transaction's gross-to-net allocation slices (S4).

    Validates each name against the ``kv_state`` vocabulary and rejects
    slices that exceed the transaction amount. 404 when the transaction
    is missing.
    """
    transaction = db.get(Transaction, transaction_id)
    if transaction is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Transaction not found",
        )
    try:
        entries = tracker_service.validate_allocations(
            db, transaction, [(item.allocation, item.amount) for item in payload]
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    tracker_service.replace_transaction_allocations(db, transaction, entries)
    return [
        IncomeAllocationResponse(allocation=allocation, amount=amount)
        for allocation, amount in entries
    ]


@router.get("/summary", response_model=TrackerSummaryResponse)
def get_summary(
    days: int = Query(default=30, ge=1, le=3650),
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> TrackerSummaryResponse:
    end = datetime.now()
    start = end - timedelta(days=days)
    summary = tracker_service.get_tracker_summary(db, start, end)
    return TrackerSummaryResponse.model_validate(summary)


@router.get("/reports/monthly", response_model=MonthlyReportResponse)
def get_monthly_report(
    year: int = Query(ge=1900, le=2200),
    month: int = Query(ge=1, le=12),
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> MonthlyReportResponse:
    try:
        report = tracker_service.monthly_report(db, year, month)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    return MonthlyReportResponse.model_validate(report)


@router.get("/export/transactions.csv")
def export_transactions(
    start: Optional[datetime] = None,
    end: Optional[datetime] = None,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> Response:
    csv_text = tracker_service.transactions_csv(db, start, end)
    return Response(
        content=csv_text,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="transactions.csv"'
        },
    )


def _recurring_response(entry: object) -> RecurringEntryResponse:
    return RecurringEntryResponse(
        id=entry.id,  # type: ignore[attr-defined]
        kind=entry.kind,  # type: ignore[attr-defined]
        description=entry.description,  # type: ignore[attr-defined]
        category=entry.category,  # type: ignore[attr-defined]
        amount=entry.amount,  # type: ignore[attr-defined]
        start_date=entry.start_date.date(),  # type: ignore[attr-defined]
        duration_months=entry.duration_months,  # type: ignore[attr-defined]
        cadence=entry.cadence,  # type: ignore[attr-defined]
        notes=entry.notes,  # type: ignore[attr-defined]
        account_id=entry.account_id,  # type: ignore[attr-defined]
    )


@router.get("/recurring/suggestions", response_model=RecurringSuggestionsResponse)
def get_recurring_suggestions(
    months: int = Query(default=6, ge=1, le=24),
    min_occurrences: int = Query(default=3, ge=2, le=12),
    kind: Optional[Literal["income", "payment"]] = Query(default=None),
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> RecurringSuggestionsResponse:
    """Detected repeating monthly patterns, suggested as recurring schedules."""
    try:
        rows = tracker_service.suggest_recurring_entries(
            db, months=months, min_occurrences=min_occurrences, kind=kind
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    return RecurringSuggestionsResponse(
        suggestions=[RecurringSuggestion.model_validate(row) for row in rows],
        window_months=months,
        min_occurrences=min_occurrences,
    )


@router.get("/recurring", response_model=List[RecurringEntryResponse])
def get_recurring_entries(
    kind: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> List[RecurringEntryResponse]:
    try:
        rows = tracker_service.list_recurring_entries(db, kind)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    return [_recurring_response(row) for row in rows]


@router.post(
    "/recurring",
    response_model=RecurringEntryResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_recurring_entry(
    payload: RecurringEntryCreate,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> RecurringEntryResponse:
    try:
        entry = tracker_service.create_recurring_entry(db, payload)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    return _recurring_response(entry)


@router.put("/recurring/{entry_id}", response_model=RecurringEntryResponse)
def update_recurring_entry(
    entry_id: int,
    payload: RecurringEntryUpdate,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> RecurringEntryResponse:
    try:
        entry = tracker_service.update_recurring_entry(db, entry_id, payload)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    if entry is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Recurring entry not found",
        )
    return _recurring_response(entry)


@router.delete("/recurring/{entry_id}")
def delete_recurring_entry(
    entry_id: int,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> dict:
    if not tracker_service.delete_recurring_entry(db, entry_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Recurring entry not found",
        )
    return {"deleted": True}
