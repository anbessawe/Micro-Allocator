"""Dashboard and ledger action endpoints."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from api.auth import require_user
from api.config import get_settings
from api.database import get_db
from api.schemas import DashboardResponse, DepositRequest, PauseRequest, PayoutRequest
from api.services import ledger as ledger_service
from api.services import sections as sections_service
from ops.config import load_config

router = APIRouter(prefix="/api", tags=["dashboard"])


def _load_runtime_config(db: Session) -> dict:
    settings = get_settings()
    try:
        cfg = load_config(settings.config_path)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Invalid configuration: {exc}",
        ) from exc
    cfg["_paper_mode"] = "true" if settings.alpaca_paper else "false"
    return sections_service.effective_investment_config(db, cfg)


@router.get("/dashboard", response_model=DashboardResponse)
def dashboard(
    db: Session = Depends(get_db), _user: str = Depends(require_user)
) -> DashboardResponse:
    cfg = _load_runtime_config(db)
    try:
        data = ledger_service.get_dashboard_data(db, cfg)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Unable to load dashboard: {exc}",
        ) from exc
    return DashboardResponse.model_validate(data)


@router.put("/pause")
def set_pause(
    payload: PauseRequest,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> dict:
    paused = ledger_service.set_paused(db, payload.paused)
    return {"paused": paused}


@router.post("/payout", status_code=status.HTTP_201_CREATED)
def create_payout(
    payload: PayoutRequest,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> dict:
    cfg = _load_runtime_config(db)
    timestamp = datetime.now().isoformat(timespec="seconds")
    ref_id = f"payout_{uuid4().hex}"
    try:
        recorded = ledger_service.record_payout(
            db,
            payload.amount,
            timestamp,
            ref_id,
            tax_rate=Decimal(str(cfg.get("tax_rate", "0.27"))),
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    return {
        "recorded": recorded,
        "message": "Payout recorded" if recorded else "Payout already recorded",
    }


@router.post("/deposit", status_code=status.HTTP_201_CREATED)
def simulate_deposit(
    payload: DepositRequest,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> dict:
    cfg = _load_runtime_config(db)
    voo_price = payload.voo_price
    if voo_price is None:
        try:
            from core.broker import get_broker

            broker = get_broker(cfg)
            voo_price = Decimal(str(broker.price("VOO")))
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Cannot determine VOO price ({exc}); supply voo_price",
            ) from exc
    if voo_price <= Decimal("0.00"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="VOO price must be positive",
        )
    try:
        recorded = ledger_service.simulate_deposit(
            db,
            payload.amount,
            voo_price,
            splits=cfg.get("splits"),
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    return {
        "recorded": recorded,
        "message": "Deposit recorded" if recorded else "Deposit already recorded",
    }
