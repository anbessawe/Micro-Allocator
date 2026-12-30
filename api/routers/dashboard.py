"""Dashboard and ledger action endpoints."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from api import auth
from api.auth import require_user
from api.config import get_settings
from api.database import get_db
from api.routers._errors import bad_request
from api.schemas import (
    DashboardResponse,
    DepositRequest,
    PauseRequest,
    PayoutRequest,
    TradingModeRequest,
    TradingModeResponse,
)
from api.services import ledger as ledger_service
from api.services import sections as sections_service
from ops.config import load_config
from ops.security import verify_password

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
    cfg["alpaca_api_key"] = settings.alpaca_api_key
    cfg["alpaca_secret_key"] = settings.alpaca_secret_key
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


@router.put("/trading-mode", response_model=TradingModeResponse)
def update_trading_mode(
    payload: TradingModeRequest,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> TradingModeResponse:
    """Switch paper/live/off. Live requires the app password; off zeroes the ledger."""
    # The EFFECTIVE hash (the kv_state UI override wins over the env one) —
    # the same password the login gate verifies, so rotating the password
    # through the UI never locks the live switch behind the stale env hash.
    encoded = auth._effective_password_hash(get_settings(), db).strip()
    if payload.mode == "live":
        if not encoded:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Sign-in is not configured; cannot verify password.",
            )
        if not verify_password(payload.password, encoded):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Password required to switch to live trading.",
            )

    ledger_reset = payload.mode == "off"
    try:
        mode = ledger_service.set_trading_mode(db, payload.mode)
        if ledger_reset:
            ledger_service.reset_ledger(db)
    except ValueError as exc:
        raise bad_request(exc) from exc
    return TradingModeResponse(mode=mode, ledger_reset=ledger_reset)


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
        raise bad_request(exc) from exc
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
        raise bad_request(exc) from exc
    return {
        "recorded": recorded,
        "message": "Deposit recorded" if recorded else "Deposit already recorded",
    }
