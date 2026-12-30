"""Session-cookie authentication for the FastAPI backend."""

from __future__ import annotations

import secrets
import threading
import time
from typing import Dict, List

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from api.config import get_settings
from api.database import get_db
from api.models import KVState
from api.schemas import LoginRequest, PasswordChangeRequest, UserResponse
from ops.security import hash_password, verify_credentials, verify_password

router = APIRouter(prefix="/api/auth", tags=["auth"])

#: KVState key holding the runtime password hash (the UI change-password
#: override). When absent the env ``APP_PASSWORD_HASH`` is the source of
#: truth; a UI-set password wins from then on. No migration — kv_state is the
#: established runtime-override store (bank-category aliases, allocation
#: vocabulary).
PASSWORD_KEY = "app_password_hash"

#: Minimum length for a UI-set password (matches ``ops.security.main``).
MIN_PASSWORD_LENGTH = 12


class LoginRateLimiter:
    """Small in-process rate limiter for failed login attempts."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._failures: Dict[str, List[float]] = {}
        self._locked_until: Dict[str, float] = {}

    def check(self, key: str, lockout_seconds: int) -> None:
        with self._lock:
            now = time.monotonic()
            until = self._locked_until.get(key, 0.0)
            if until > now:
                remaining = max(1, int(until - now) + 1)
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=f"Too many failed attempts. Try again in {remaining}s.",
                )
            if until and until <= now:
                self._locked_until.pop(key, None)

    def record_failure(
        self, key: str, max_failures: int, lockout_seconds: int
    ) -> None:
        with self._lock:
            now = time.monotonic()
            attempts = [t for t in self._failures.get(key, []) if now - t < 300.0]
            attempts.append(now)
            if len(attempts) >= max_failures:
                self._locked_until[key] = now + lockout_seconds
                self._failures.pop(key, None)
            else:
                self._failures[key] = attempts

    def reset(self, key: str) -> None:
        with self._lock:
            self._failures.pop(key, None)
            self._locked_until.pop(key, None)


rate_limiter = LoginRateLimiter()


def _client_key(request: Request) -> str:
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def require_user(request: Request) -> str:
    """Dependency that enforces an authenticated session."""
    username = request.session.get("username")
    if request.session.get("authenticated") is not True:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
        )
    return str(username or "owner")


@router.get("/me", response_model=UserResponse)
def me(request: Request, db: Session = Depends(get_db)) -> UserResponse:
    settings = get_settings()
    encoded = _effective_password_hash(settings, db)
    configured = bool(encoded)
    authenticated = request.session.get("authenticated") is True
    username = str(request.session.get("username") or settings.app_username or "")
    return UserResponse(
        authenticated=authenticated, username=username, configured=configured
    )


@router.post("/login", response_model=UserResponse)
def login(
    request: Request,
    payload: LoginRequest,
    db: Session = Depends(get_db),
) -> UserResponse:
    settings = get_settings()
    encoded = _effective_password_hash(settings, db)
    if not encoded:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Sign-in is not configured. Set APP_PASSWORD_HASH.",
        )
    key = _client_key(request)
    rate_limiter.check(key, settings.login_lockout_seconds)
    expected_username = settings.app_username.strip()
    username = payload.username.strip()

    # Always run password verification to avoid a trivial username timing oracle.
    valid = verify_credentials(
        username if expected_username else "",
        payload.password,
        expected_username,
        encoded,
    )
    if not valid:
        rate_limiter.record_failure(
            key, settings.login_max_failures, settings.login_lockout_seconds
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid credentials.",
        )

    rate_limiter.reset(key)
    request.session.clear()
    request.session["authenticated"] = True
    request.session["username"] = expected_username or username or "owner"
    return UserResponse(
        authenticated=True,
        username=request.session["username"],
        configured=True,
    )


def _effective_password_hash(settings, db: Session) -> str:
    """The password hash in force: the kv_state UI override, else the env one.

    The kv_state row (``app_password_hash``) is written by
    ``POST /api/auth/password``; any storage problem degrades to the env hash
    so a malformed row never locks the user out.
    """
    try:
        row = db.get(KVState, PASSWORD_KEY)
        if row is not None and row.value.strip():
            return row.value.strip()
    except Exception:
        pass
    return settings.app_password_hash.strip()


@router.post("/password", response_model=UserResponse)
def change_password(
    request: Request,
    payload: PasswordChangeRequest,
    db: Session = Depends(get_db),
) -> UserResponse:
    """Change the dashboard password from the UI (requires a session).

    Verifies the current password against the effective hash, enforces the
    12-character minimum and the confirm match, then persists the new hash
    into kv_state (overriding the env ``APP_PASSWORD_HASH``). Rate-limited
    like login so a stolen session can't brute-force the new password.
    """
    settings = get_settings()
    require_user(request)
    key = _client_key(request)
    rate_limiter.check(key, settings.login_lockout_seconds)
    encoded = _effective_password_hash(settings, db)
    if not encoded:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Sign-in is not configured. Set APP_PASSWORD_HASH.",
        )
    current = payload.current_password
    new = payload.new_password
    confirm = payload.confirm_password
    if len(new) < MIN_PASSWORD_LENGTH:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"New password must be at least {MIN_PASSWORD_LENGTH} characters.",
        )
    if new != confirm:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="New password and confirmation do not match.",
        )
    if not verify_password(current, encoded):
        rate_limiter.record_failure(
            key, settings.login_max_failures, settings.login_lockout_seconds
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Current password is incorrect.",
        )
    if verify_password(new, encoded):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="New password must differ from the current one.",
        )
    rate_limiter.reset(key)
    row = db.get(KVState, PASSWORD_KEY)
    if row is None:
        db.add(KVState(key=PASSWORD_KEY, value=hash_password(new)))
    else:
        row.value = hash_password(new)
    db.commit()
    return UserResponse(
        authenticated=True,
        username=str(
            request.session.get("username")
            or settings.app_username
            or "owner"
        ),
        configured=True,
    )


@router.post("/logout", response_model=UserResponse)
def logout(request: Request, db: Session = Depends(get_db)) -> UserResponse:
    settings = get_settings()
    request.session.clear()
    return UserResponse(
        authenticated=False,
        # The EFFECTIVE hash (the kv_state UI override wins over the env one)
        # — the same `configured` semantics GET /api/auth/me reports, so a
        # logout never claims sign-in is unconfigured after a UI rotation.
        configured=bool(_effective_password_hash(settings, db).strip()),
    )


def session_secret(settings_secret: str) -> str:
    """Return a configured session secret or an ephemeral development secret."""
    secret = settings_secret.strip()
    if secret:
        return secret
    return secrets.token_urlsafe(48)
