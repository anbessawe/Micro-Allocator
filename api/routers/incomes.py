"""Incomes section endpoints — the S4 gross-to-net rehaul (§5.1/D4/D12).

Sources CRUD, the editable allocation vocabulary, and the
gross-to-net waterfall report. The waterfall is deterministic and
LLM-free; money travels as decimal strings (Decimal TEXT rule).

No ``from __future__ import annotations``: the ``Optional[date]`` query
params must resolve eagerly — pydantic's TypeAdapter chokes on the
ForwardRef the future import creates (the sections router does the same).
"""

from datetime import date, datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from api.auth import require_user
from api.database import get_db
from api.routers._errors import bad_request
from api.schemas import (
    AllocationCreate,
    AllocationVocabularyResponse,
    IncomeSourceBindRequest,
    IncomeSourceCreate,
    IncomeSourceResponse,
    IncomeSourceSuggestionsResponse,
    IncomeSourceSuggestion,
    IncomeSourceUpdate,
    IncomeSourcesResponse,
    IncomeWaterfallResponse,
)
from api.services import incomes as incomes_service

router = APIRouter(prefix="/api/incomes", tags=["incomes"])


def _sources_response(entries: List[object]) -> IncomeSourcesResponse:
    return IncomeSourcesResponse(
        sources=[
            IncomeSourceResponse.model_validate(entry) for entry in entries
        ]
    )


@router.get("/sources", response_model=IncomeSourcesResponse)
def list_sources(
    db: Session = Depends(get_db), _user: str = Depends(require_user)
) -> IncomeSourcesResponse:
    """All income sources, alphabetically by name."""
    return _sources_response(incomes_service.list_sources(db))


@router.get("/sources/suggestions", response_model=IncomeSourceSuggestionsResponse)
def propose_source_suggestions(
    db: Session = Depends(get_db), _user: str = Depends(require_user)
) -> IncomeSourceSuggestionsResponse:
    """Propose source name + kind + bind needles for the unassigned rows (§12.7zk).

    Deterministic family grouping over the unbound positive non-transfer
    income rows (largest family first). A family whose label matches an
    existing source name carries its ``existing_source_id`` — the UI can
    offer a plain bind instead of a create. The accept path is the
    existing create + bind endpoints (one POST + one PUT per proposal).
    """
    return IncomeSourceSuggestionsResponse(
        suggestions=[
            IncomeSourceSuggestion.model_validate(entry)
            for entry in incomes_service.propose_income_source_suggestions(db)
        ]
    )


@router.post(
    "/sources",
    response_model=IncomeSourceResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_source(
    payload: IncomeSourceCreate,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> IncomeSourceResponse:
    """Create one source; 400 blank name, 409 duplicate name."""
    try:
        source = incomes_service.create_source(db, payload.name, payload.kind, payload.notes)
    except incomes_service.IncomeSourceConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc
    except ValueError as exc:
        raise bad_request(exc) from exc
    return IncomeSourceResponse.model_validate(source)


@router.put("/sources/{source_id}", response_model=IncomeSourceResponse)
def update_source(
    source_id: int,
    payload: IncomeSourceUpdate,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> IncomeSourceResponse:
    """Rename/re-knock one source; 400 blank, 404 missing, 409 collision."""
    try:
        source = incomes_service.update_source(
            db, source_id, payload.name, payload.kind, payload.notes
        )
    except incomes_service.IncomeSourceNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    except incomes_service.IncomeSourceConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc
    except ValueError as exc:
        raise bad_request(exc) from exc
    return IncomeSourceResponse.model_validate(source)


@router.delete("/sources/{source_id}")
def delete_source(
    source_id: int,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> dict:
    """Delete one source; 404 when missing."""
    if not incomes_service.delete_source(db, source_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Income source not found"
        )
    return {"deleted": True}


@router.put("/sources/{source_id}/bind")
def bind_source(
    source_id: int,
    payload: IncomeSourceBindRequest,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> dict:
    """Bulk-bind unbound income transactions to a source.

    The "income from where" wiring: payroll deposits land Unassigned at
    import; once the source exists this endpoint binds the matching rows
    (optional description filter). 404 when the source is missing.
    """
    try:
        count = incomes_service.bind_transactions_to_source(
            db, source_id, payload.description_contains
        )
    except incomes_service.IncomeSourceNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    return {
        "bound": count,
        "message": f"{count} transaction{'s' if count != 1 else ''} bound to the source",
    }


@router.get("/allocations", response_model=AllocationVocabularyResponse)
def list_allocations(
    db: Session = Depends(get_db), _user: str = Depends(require_user)
) -> AllocationVocabularyResponse:
    """The editable allocation vocabulary (KVState-backed, D12)."""
    return AllocationVocabularyResponse(
        allocations=incomes_service.list_allocations(db)
    )


@router.post("/allocations", response_model=AllocationVocabularyResponse)
def add_allocation(
    payload: AllocationCreate,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> AllocationVocabularyResponse:
    """Append one allocation name; 400 blank, 409 duplicate."""
    try:
        values = incomes_service.add_allocation(db, payload.allocation)
    except ValueError as exc:
        if "already exists" in str(exc):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail=str(exc)
            ) from exc
        raise bad_request(exc) from exc
    return AllocationVocabularyResponse(allocations=values)


@router.delete("/allocations/{name}", response_model=AllocationVocabularyResponse)
def remove_allocation(
    name: str,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> AllocationVocabularyResponse:
    """Remove one allocation name; 400 unknown name."""
    try:
        values = incomes_service.remove_allocation(db, name)
    except ValueError as exc:
        raise bad_request(exc) from exc
    return AllocationVocabularyResponse(allocations=values)


@router.get("/waterfall", response_model=IncomeWaterfallResponse)
def income_waterfall(
    days: int = Query(default=90, ge=1, le=3650),
    start: Optional[date] = Query(default=None),
    end: Optional[date] = Query(default=None),
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> IncomeWaterfallResponse:
    """The gross-to-net waterfall report (§5.6 Incomes row, D4/D5/D12).

    ``start``/``end`` (ISO dates, the PeriodPicker's custom range) win over
    the trailing ``days`` window; an inverted or oversized range is a 400.
    """
    window_start = (
        datetime(start.year, start.month, start.day) if start is not None else None
    )
    window_end = (
        datetime(end.year, end.month, end.day, 23, 59, 59, 999999)
        if end is not None
        else None
    )
    try:
        data = incomes_service.income_waterfall(db, days, window_start, window_end)
    except ValueError as exc:
        raise bad_request(exc) from exc
    return IncomeWaterfallResponse.model_validate(
        {
            **data,
            "by_source": [
                {"source": source, "amount": amount}
                for source, amount in data["by_source"].items()
            ],
            "by_allocation": [
                {"allocation": allocation, "amount": amount}
                for allocation, amount in data["by_allocation"].items()
            ],
        }
    )
