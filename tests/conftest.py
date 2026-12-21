"""Shared pytest configuration for the whole test suite.

Two jobs:

1. Apply the test environment (in-memory SQLite, test credentials, config
   path) at import time — pytest loads the root ``conftest.py`` before any
   test module, so this no longer depends on which module pytest happens to
   import first. ``api.database`` builds its engine and ``api.main`` builds
   the app the first time those modules are imported, so the variables must
   already be set.
2. Provide the one shared ``client`` fixture. Every API test module used to
   redefine the identical ``Base.metadata.drop_all`` / ``init_db`` /
   ``TestClient(app)`` fixture against the module-level in-memory engine;
   keeping it here removes that duplication and keeps the fresh-database
   contract in one place.
"""

from __future__ import annotations

from typing import Iterator

import pytest
from fastapi.testclient import TestClient

from tests.support import apply_test_environment

apply_test_environment()

from api import models  # noqa: E402,F401  (register ORM models)
from api.database import Base, engine, init_db  # noqa: E402
from api.main import app  # noqa: E402


@pytest.fixture()
def client() -> Iterator[TestClient]:
    """A fresh, seeded, unauthenticated API client on the shared in-memory DB."""
    Base.metadata.drop_all(bind=engine)
    init_db()
    with TestClient(app) as test_client:
        yield test_client
