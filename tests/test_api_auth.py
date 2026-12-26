"""Auth-route tests: login, /me, and the UI change-password slice.

The password model is env-first with a kv_state runtime override
(``app_password_hash``): ``APP_PASSWORD_HASH`` seeds the hash, and a UI-set
password (``POST /api/auth/password``) wins from then on. These tests pin
both halves — the override persists across requests and the env hash stays
the fallback.

The login rate limiter is module-global keyed by client host, so every test
resets it (the lockout otherwise leaks into later test modules that share
the "testclient" host key).
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from api.auth import rate_limiter
from ops.security import hash_password, verify_password
from tests.support import PASSWORD, login

NEW_PASSWORD = "another correct horse battery"


@pytest.fixture(autouse=True)
def _reset_rate_limiter():
    """Clear the login rate limiter between tests (no cross-module lockout)."""
    rate_limiter._failures.clear()
    rate_limiter._locked_until.clear()
    yield
    rate_limiter._failures.clear()
    rate_limiter._locked_until.clear()


def _change(
    client: TestClient,
    current: str,
    new: str,
    confirm: str | None = None,
):
    return client.post(
        "/api/auth/password",
        json={
            "current_password": current,
            "new_password": new,
            "confirm_password": confirm if confirm is not None else new,
        },
    )


def test_change_password_requires_a_session(client: TestClient) -> None:
    response = _change(client, PASSWORD, NEW_PASSWORD)
    assert response.status_code == 401


def test_change_password_wrong_current_is_401(client: TestClient) -> None:
    login(client)
    response = _change(client, "wrong password here", NEW_PASSWORD)
    assert response.status_code == 401
    assert "Current password is incorrect" in response.json()["detail"]


def test_change_password_short_new_is_400(client: TestClient) -> None:
    login(client)
    response = _change(client, PASSWORD, "short1")
    assert response.status_code == 400
    assert "at least 12 characters" in response.json()["detail"]


def test_change_password_mismatched_confirm_is_400(client: TestClient) -> None:
    login(client)
    response = _change(client, PASSWORD, NEW_PASSWORD, confirm="nope nope nope nope")
    assert response.status_code == 400
    assert "do not match" in response.json()["detail"]


def test_change_password_same_as_current_is_400(client: TestClient) -> None:
    login(client)
    response = _change(client, PASSWORD, PASSWORD)
    assert response.status_code == 400
    assert "differ from the current" in response.json()["detail"]


def test_change_password_then_login_with_the_new_one(client: TestClient) -> None:
    login(client)
    response = _change(client, PASSWORD, NEW_PASSWORD)
    assert response.status_code == 200, response.text
    assert response.json()["authenticated"] is True

    # The new password logs in; the old one no longer does.
    again = client.post(
        "/api/auth/login", json={"username": "owner", "password": NEW_PASSWORD}
    )
    assert again.status_code == 200, again.text
    stale = client.post(
        "/api/auth/login", json={"username": "owner", "password": PASSWORD}
    )
    assert stale.status_code == 401

    # A fresh client (new session, same DB) also accepts the new password —
    # the kv_state override persists across requests.
    fresh = TestClient(client.app)
    ok = fresh.post(
        "/api/auth/login", json={"username": "owner", "password": NEW_PASSWORD}
    )
    assert ok.status_code == 200, ok.text


def test_change_password_twice_chains(client: TestClient) -> None:
    login(client)
    assert _change(client, PASSWORD, NEW_PASSWORD).status_code == 200
    second = "third correct horse battery"
    assert _change(client, NEW_PASSWORD, second).status_code == 200
    ok = client.post(
        "/api/auth/login", json={"username": "owner", "password": second}
    )
    assert ok.status_code == 200


def test_kv_state_row_is_the_pbkdf2_hash(client: TestClient) -> None:
    login(client)
    assert _change(client, PASSWORD, NEW_PASSWORD).status_code == 200
    from api.database import SessionLocal
    from api.models import KVState

    with SessionLocal() as db:
        row = db.get(KVState, "app_password_hash")
        assert row is not None
        assert row.value.startswith("pbkdf2_sha256:")
        assert verify_password(NEW_PASSWORD, row.value)


def test_me_reports_configured_after_env_only(client: TestClient) -> None:
    # No kv_state override yet — /me is configured from the env hash.
    response = client.get("/api/auth/me")
    assert response.status_code == 200
    assert response.json()["configured"] is True


def test_login_rate_limiter_blocks_repeated_bad_current(client: TestClient) -> None:
    login(client)
    # Five bad current-password attempts lock the change route briefly.
    for _ in range(5):
        assert _change(client, "wrong password here", NEW_PASSWORD).status_code == 401
    response = _change(client, PASSWORD, NEW_PASSWORD)
    assert response.status_code == 429


def test_env_hash_still_works_when_no_override(client: TestClient) -> None:
    # The seeded env hash verifies unchanged (regression guard for the
    # _effective_password_hash fallback).
    ok = client.post(
        "/api/auth/login", json={"username": "owner", "password": PASSWORD}
    )
    assert ok.status_code == 200


def test_hash_password_helper_round_trip() -> None:
    encoded = hash_password("some new password", iterations=100_000)
    assert verify_password("some new password", encoded)
    assert not verify_password("other password", encoded)
