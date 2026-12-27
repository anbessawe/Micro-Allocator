"""Accounts endpoints: CRUD, matching, activity and the transfer ledger (S1+S2)."""

from __future__ import annotations

from typing import Dict

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from api.auth import require_user
from api.database import get_db, money, parse_decimal
from api.models import Transfer
from api.routers._errors import bad_request
from api.schemas import (
    AccountActivityResponse,
    AccountBindRequest,
    AccountBindResult,
    AccountCreate,
    AccountResponse,
    AccountUpdate,
    AccountsResponse,
    BankingForecastResponse,
    CashPositionResponse,
    DebtSummaryResponse,
    FinancialInstitutionCreate,
    FinancialInstitutionResponse,
    FinancialInstitutionsResponse,
    ReconciliationResponse,
    TransferRow,
    TransferUpdate,
    TransfersMonthlyResponse,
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
        raise bad_request(exc) from exc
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
        raise bad_request(exc) from exc


@router.get("/institutions", response_model=FinancialInstitutionsResponse)
def list_institutions(
    db: Session = Depends(get_db), _user: str = Depends(require_user)
) -> FinancialInstitutionsResponse:
    """§12.7zvv: the financial-institution list (the entity tier above
    the accounts — Capital One, NFCU, BOA; alias families folded)."""
    return accounts_service.list_institution_responses(db)


@router.post(
    "/institutions",
    response_model=FinancialInstitutionResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_institution(
    payload: FinancialInstitutionCreate,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> FinancialInstitutionResponse:
    """Create one institution (+ alias variants); 400 blank/claimed name."""
    try:
        institution = accounts_service.create_institution(db, payload)
    except ValueError as exc:
        raise bad_request(exc) from exc
    return accounts_service.institution_response(institution)


@router.get("/transfers", response_model=TransfersResponse)
def list_transfers(
    db: Session = Depends(get_db), _user: str = Depends(require_user)
) -> TransfersResponse:
    """The transfer ledger: one row per inter-account move (S2 / D2)."""
    return accounts_service.transfers_ledger(db)


@router.get("/transfers/monthly", response_model=TransfersMonthlyResponse)
def transfers_monthly_route(
    db: Session = Depends(get_db), _user: str = Depends(require_user)
) -> TransfersMonthlyResponse:
    """§12.7zl: the monthly transfer totals — the internal-flow chart.

    Full history (no window params): one point per calendar month from the
    first to the last transfer, zeros included so the x-axis is continuous.
    """
    return accounts_service.transfers_monthly(db)


@router.delete("/transfers/orphans")
def purge_orphan_transfers_route(
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> dict:
    """Delete every legless Transfer row (§12.7zk ghost sweep).

    A Transfer whose legs are all gone (the pair died with a revert, or a
    partial cross-batch revert) is an orphan: no account sides, no legs to
    pair — the Banking-settings backfill can never complete it. The
    ledger-hygiene sweep that pairs with the reset script.
    """
    purged = accounts_service.purge_orphan_transfers(db)
    return {"purged": purged}


@router.put("/transfers/{transfer_id}", response_model=TransferRow)
def update_transfer(
    transfer_id: int,
    payload: TransferUpdate,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> TransferRow:
    """Partial edit of one transfer (sides, legs, note, amount, date).

    404 for an unknown transfer/leg/account id; 400 on a validation
    failure (leg collision, amount mismatch, blank update).
    """
    try:
        transfer = accounts_service.update_transfer(db, transfer_id, payload)
    except accounts_service.AccountNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    except ValueError as exc:
        raise bad_request(exc) from exc
    return _transfer_row_response(transfer, db)


@router.delete("/transfers/{transfer_id}")
def delete_transfer(
    transfer_id: int,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> dict:
    """Delete one transfer; its legs survive as standalone rows."""
    if not accounts_service.delete_transfer(db, transfer_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Transfer not found",
        )
    return {"deleted": True}


def _transfer_row_response(transfer: Transfer, db: Session) -> TransferRow:
    """The ledger row for one (possibly just-edited) transfer.

    Mirrors the service's ``transfers_ledger`` row shape: the account
    labels come from the bound sides and ``partially_bound`` flags a
    missing side.
    """
    labels: Dict[int, str] = {
        account.id: accounts_service._account_label(account)
        for account in accounts_service._list_accounts(db)
    }
    amount = money(
        parse_decimal(transfer.amount, field="transfers.amount"),
        field="transfers.amount",
    )
    return TransferRow(
        id=transfer.id,
        transfer_date=transfer.transfer_date,
        amount=amount,
        from_account_id=transfer.from_account_id,
        to_account_id=transfer.to_account_id,
        from_label=labels.get(transfer.from_account_id or -1, ""),
        to_label=labels.get(transfer.to_account_id or -1, ""),
        note=accounts_service._collapse(transfer.note),
        partially_bound=(
            transfer.from_account_id is None or transfer.to_account_id is None
        ),
    )


@router.get("/reconciliation", response_model=ReconciliationResponse)
def get_reconciliation(
    db: Session = Depends(get_db), _user: str = Depends(require_user)
) -> ReconciliationResponse:
    """Deposit/transfer/loan reconciliation summary (S3 / §5.4/R4)."""
    return reconciliation_service.reconciliation_report(db)


@router.post("/reconciliation/auto")
def auto_reconcile_transfers(
    db: Session = Depends(get_db), _user: str = Depends(require_user)
) -> dict:
    """§12.7zxh: pair leftover equal-amount transfer legs across accounts.

    The reconciliation section's Auto reconcile button: the import left a
    same-amount leg unpaired because its counterpart lives on another
    statement (the checking card payment ↔ the card statement's inflow);
    this deterministically pairs those leftovers. ``{"paired": n}``.
    """
    return {"paired": reconciliation_service.auto_reconcile_transfers(db)}


@router.get("/cash", response_model=CashPositionResponse)
def cash_position(
    db: Session = Depends(get_db), _user: str = Depends(require_user)
) -> CashPositionResponse:
    """The true cash view: asset-account balances + the suggested starting
    cash (Slice A / §12.7l). Balances come from statement imports or the
    manual ``PUT /api/accounts/{id}`` balance field."""
    return accounts_service.cash_position(db)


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
        raise bad_request(exc) from exc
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
        raise bad_request(exc) from exc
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
