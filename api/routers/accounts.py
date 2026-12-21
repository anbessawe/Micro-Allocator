"""Accounts endpoints: CRUD, matching, activity and the transfer ledger (S1+S2)."""

from __future__ import annotations

from typing import List

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from api.auth import require_user
from api.database import get_db
from api.schemas import (
    AccountActivityResponse,
    AccountBindRequest,
    AccountBindResult,
    AccountCreate,
    AccountResponse,
    AccountUpdate,
    AccountsResponse,
    BankingForecastResponse,
    DebtSummaryResponse,
    ReconciliationResponse,
    TransfersResponse,
)
from api.services import accounts as accounts_service
from api.services import banking as banking_service
from api.services import reconciliation as reconciliation_service

router = APIRouter(prefix="/api/accounts", tags=["accounts"])


def _account_response(account: object, counts: dict[int, int]) -> AccountResponse:
    """Validate an account model into its response with the bound count."""
    response = AccountResponse.model_validate(account)
    response.transaction_count = counts.get(account.id, 0)  # type: ignore[attr-defined]
    return response


@router.get("", response_model=AccountsResponse)
def list_accounts(
    db: Session = Depends(get_db), _user: str = Depends(require_user)
) -> AccountsResponse:
    """All accounts with their bound-transaction counts."""
    counts = accounts_service.transaction_counts(db)
    return AccountsResponse(
        accounts=[
            _account_response(account, counts)
            for account in accounts_service.list_accounts(db)
        ]
    )


@router.post(
    "",
    response_model=AccountResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_account(
    payload: AccountCreate,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> AccountResponse:
    """Create one account; 400 blank fields, 409 duplicate key."""
    try:
        account = accounts_service.create_account(db, payload)
    except accounts_service.AccountConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    return _account_response(account, {})


@router.get("/activity/{account_id}", response_model=AccountActivityResponse)
def get_account_activity(
    account_id: int,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> AccountActivityResponse:
    """Monthly in/out series for one account + unbound-transaction stats."""
    try:
        return accounts_service.account_activity(db, account_id)
    except accounts_service.AccountNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc


@router.get("/transfers", response_model=TransfersResponse)
def list_transfers(
    db: Session = Depends(get_db), _user: str = Depends(require_user)
) -> TransfersResponse:
    """The transfer ledger: one row per inter-account move (S2 / D2)."""
    return accounts_service.transfers_ledger(db)


@router.get("/reconciliation", response_model=ReconciliationResponse)
def get_reconciliation(
    db: Session = Depends(get_db), _user: str = Depends(require_user)
) -> ReconciliationResponse:
    """Deposit/transfer/loan reconciliation summary (S3 / §5.4/R4)."""
    return reconciliation_service.reconciliation_report(db)


@router.get("/forecast", response_model=BankingForecastResponse)
def banking_forecast(
    months: int = Query(default=12, ge=1, le=120),
    projection_months: int = Query(default=12, ge=1, le=60),
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> BankingForecastResponse:
    """Per-account balance curves + trailing-average projections (S5)."""
    try:
        data = banking_service.banking_balance_forecast(
            db, months=months, projection_months=projection_months
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    return BankingForecastResponse.model_validate(data)


@router.get("/debt-summary", response_model=DebtSummaryResponse)
def debt_summary(
    db: Session = Depends(get_db), _user: str = Depends(require_user)
) -> DebtSummaryResponse:
    """The combined mortgage/debt summary (S5 / D6+D13)."""
    return DebtSummaryResponse.model_validate(banking_service.debt_summary(db))


@router.get("/{account_id}", response_model=AccountResponse)
def get_account(
    account_id: int,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> AccountResponse:
    """One account; 404 when missing."""
    account = accounts_service.get_account(db, account_id)
    if account is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Account not found"
        )
    return _account_response(account, accounts_service.transaction_counts(db))


@router.put("/{account_id}", response_model=AccountResponse)
def update_account(
    account_id: int,
    payload: AccountUpdate,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> AccountResponse:
    """Partial update; 400 no fields, 404 missing, 409 re-key collision."""
    try:
        account = accounts_service.update_account(db, account_id, payload)
    except accounts_service.AccountNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    except accounts_service.AccountConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    return _account_response(account, accounts_service.transaction_counts(db))


@router.delete("/{account_id}")
def delete_account(
    account_id: int,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> dict:
    """Delete one account and unbind its transactions; 404 when missing."""
    if not accounts_service.delete_account(db, account_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Account not found"
        )
    return {"deleted": True}


@router.post("/bind", response_model=AccountBindResult)
def bind_transactions(
    payload: AccountBindRequest,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> AccountBindResult:
    """Bind unbound transactions (optionally one batch) to one account."""
    try:
        bound = accounts_service.bind_transactions(
            db, payload.account_id, payload.import_batch_id
        )
    except accounts_service.AccountNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    return AccountBindResult(bound=bound, account_id=payload.account_id)