"""Session-cookie authentication for the FastAPI backend."""

from __future__ import annotations

import hmac
import secrets
import threading
import time
from typing import Dict, List

from fastapi import APIRouter, HTTPException, Request, status

from api.config import get_settings
from api.schemas import LoginRequest, UserResponse
from ops.security import verify_credentials

router = APIRouter(prefix="/api/auth", tags=["auth"])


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
def me(request: Request) -> UserResponse:
    settings = get_settings()
    configured = bool(settings.app_password_hash.strip())
    authenticated = request.session.get("authenticated") is True
    username = str(request.session.get("username") or settings.app_username or "")
    return UserResponse(
        authenticated=authenticated, username=username, configured=configured
    )


@router.post("/login", response_model=UserResponse)
def login(request: Request, payload: LoginRequest) -> UserResponse:
    settings = get_settings()
    encoded = settings.app_password_hash.strip()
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


@router.post("/logout", response_model=UserResponse)
def logout(request: Request) -> UserResponse:
    settings = get_settings()
    request.session.clear()
    return UserResponse(
        authenticated=False,
        configured=bool(settings.app_password_hash.strip()),
    )


def session_secret(settings_secret: str) -> str:
    """Return a configured session secret or an ephemeral development secret."""
    secret = settings_secret.strip()
    if secret:
        return secret
    return secrets.token_urlsafe(48)
