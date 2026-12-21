"""Shared test helpers for the API integration tests.

Every API test module used to duplicate the same environment bootstrap
(``DATABASE_URL``/credentials/``CONFIG_PATH`` set before importing ``api``,
an in-memory SQLite engine, the drop-all/init-db fixture and the login
helper). The environment bootstrap now lives in ``tests/conftest.py`` which
pytest imports before any test module; this module holds the pieces that
callers import directly.
"""

from __future__ import annotations

import os
from pathlib import Path

from fastapi.testclient import TestClient

from ops.security import hash_password

#: Password for the test owner account seeded into ``APP_PASSWORD_HASH``.
PASSWORD = "correct horse battery staple"


def apply_test_environment() -> None:
    """Point the API at an in-memory SQLite database with test credentials.

    Must run BEFORE any ``api`` module is imported: ``api.database`` builds
    its engine and ``api.main`` creates the app at import time, reading the
    environment once. Assignment (not ``setdefault``) so ambient shell
    variables never leak into the test run.
    """
    os.environ["DATABASE_URL"] = "sqlite+pysqlite:///:memory:"
    os.environ["APP_USERNAME"] = "owner"
    os.environ["APP_PASSWORD_HASH"] = hash_password(
        PASSWORD, iterations=100_000, salt=b"0123456789abcdef"
    )
    os.environ["SESSION_SECRET"] = "test-session-secret"
    os.environ["ALPACA_PAPER"] = "true"
    os.environ["CONFIG_PATH"] = str(
        Path(__file__).resolve().parent.parent / "config.yaml"
    )


def login(client: TestClient) -> None:
    """Authenticate ``client``'s session cookie as the test owner."""
    response = client.post(
        "/api/auth/login", json={"username": "owner", "password": PASSWORD}
    )
    assert response.status_code == 200, response.text
    assert response.json()["authenticated"] is True
