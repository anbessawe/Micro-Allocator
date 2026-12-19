"""API integration tests for the named-scenario CRUD endpoints.

Covers ``GET/POST /api/scenarios`` and ``PUT/DELETE /api/scenarios/{id}``:
auth gating, the full create/list/update/delete round trip, per-section
duplicate-name conflicts, payload validation (no JSON floats, bounded size),
and the per-section scenario limit. Runs against an in-memory SQLite database
so tests stay fast and isolated.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ops.security import hash_password

PASSWORD = "correct horse battery staple"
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

from api import models  # noqa: E402,F401  (register ORM models)
from api.database import Base, engine, init_db  # noqa: E402
from api.main import app  # noqa: E402


@pytest.fixture()
def client():
    Base.metadata.drop_all(bind=engine)
    init_db()
    with TestClient(app) as test_client:
        yield test_client


def _login(client: TestClient) -> None:
    response = client.post(
        "/api/auth/login", json={"username": "owner", "password": PASSWORD}
    )
    assert response.status_code == 200, response.text
    assert response.json()["authenticated"] is True


def _create_scenario(
    client: TestClient, section: str, name: str, payload: dict
) -> dict:
    """POST one scenario and assert the documented 201 contract."""
    response = client.post(
        "/api/scenarios",
        json={"section": section, "name": name, "payload": payload},
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_scenarios_require_auth(client: TestClient) -> None:
    # Every scenario endpoint is session-gated before any DB work happens.
    assert client.get("/api/scenarios").status_code == 401
    assert (
        client.post(
            "/api/scenarios",
            json={"section": "incomes", "name": "X", "payload": {}},
        ).status_code
        == 401
    )
    assert client.put("/api/scenarios/1", json={"name": "X"}).status_code == 401
    assert client.delete("/api/scenarios/1").status_code == 401


def test_scenario_crud_round_trip(client: TestClient) -> None:
    _login(client)

    # Create trims the stored name and round-trips the payload verbatim.
    payload = {
        "version": 1,
        "section": "incomes",
        "scenario": {"months": "24"},
        "levers": {"Salary": "6500.00"},
    }
    created = client.post(
        "/api/scenarios",
        json={"section": "incomes", "name": "  Raise  ", "payload": payload},
    )
    assert created.status_code == 201, created.text
    created_data = created.json()
    assert created_data["name"] == "Raise"
    assert created_data["section"] == "incomes"
    assert created_data["payload"] == payload
    assert isinstance(created_data["id"], int)
    assert created_data["created_at"]
    assert created_data["updated_at"]

    # The same name is allowed in a different section.
    layoff = _create_scenario(client, "payments", "layoff", {"months": "12"})
    assert layoff["section"] == "payments"

    bonus = _create_scenario(client, "incomes", "bonus", {"months": "12"})

    # Section listing is case-insensitively alphabetical within the section.
    sectioned = client.get("/api/scenarios", params={"section": "incomes"})
    assert sectioned.status_code == 200, sectioned.text
    sectioned_data = sectioned.json()
    assert [item["name"] for item in sectioned_data] == ["bonus", "Raise"]

    # The unscoped listing returns every scenario across sections.
    all_scenarios = client.get("/api/scenarios")
    assert all_scenarios.status_code == 200, all_scenarios.text
    assert len(all_scenarios.json()) == 3

    # Rename + payload replacement in one PUT.
    updated = client.put(
        f"/api/scenarios/{bonus['id']}",
        json={"name": "Bonus plan", "payload": {"months": "6"}},
    )
    assert updated.status_code == 200, updated.text
    updated_data = updated.json()
    assert updated_data["name"] == "Bonus plan"
    assert updated_data["payload"] == {"months": "6"}
    assert updated_data["id"] == bonus["id"]
    assert updated_data["updated_at"] >= updated_data["created_at"]

    # Delete removes it; a second delete is a 404 and the list reflects it.
    deleted = client.delete(f"/api/scenarios/{bonus['id']}")
    assert deleted.status_code == 200, deleted.text
    assert deleted.json() == {"deleted": True}

    again = client.delete(f"/api/scenarios/{bonus['id']}")
    assert again.status_code == 404

    remaining = client.get("/api/scenarios").json()
    assert len(remaining) == 2
    assert {item["name"] for item in remaining} == {"Raise", "layoff"}


def test_scenario_duplicate_name_conflicts(client: TestClient) -> None:
    _login(client)

    raise_scenario = _create_scenario(
        client, "incomes", "Raise", {"scenario": {"months": "24"}}
    )

    # Names are compared case-insensitively within a section.
    conflict = client.post(
        "/api/scenarios",
        json={"section": "incomes", "name": "raise", "payload": {}},
    )
    assert conflict.status_code == 409, conflict.text

    # The same name in a different section is fine.
    other_section = client.post(
        "/api/scenarios",
        json={"section": "overall", "name": "Raise", "payload": {}},
    )
    assert other_section.status_code == 201, other_section.text

    # Renaming into an existing section name conflicts.
    _create_scenario(client, "incomes", "A", {})
    scenario_b = _create_scenario(client, "incomes", "B", {})
    rename_conflict = client.put(
        f"/api/scenarios/{scenario_b['id']}", json={"name": "a"}
    )
    assert rename_conflict.status_code == 409, rename_conflict.text

    # Renaming to its own current name does not self-conflict.
    self_rename = client.put(
        f"/api/scenarios/{raise_scenario['id']}", json={"name": "Raise"}
    )
    assert self_rename.status_code == 200, self_rename.text
    assert self_rename.json()["name"] == "Raise"


def test_scenario_validation_rejects_bad_payloads(client: TestClient) -> None:
    _login(client)

    # Unknown section is rejected by the Literal constraint.
    assert (
        client.post(
            "/api/scenarios",
            json={"section": "bogus", "name": "X", "payload": {}},
        ).status_code
        == 422
    )

    # Blank and over-long names are rejected.
    assert (
        client.post(
            "/api/scenarios",
            json={"section": "incomes", "name": "   ", "payload": {}},
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/scenarios",
            json={"section": "incomes", "name": "x" * 81, "payload": {}},
        ).status_code
        == 422
    )

    # JSON floats anywhere in the payload are rejected (money is strings).
    assert (
        client.post(
            "/api/scenarios",
            json={
                "section": "incomes",
                "name": "float",
                "payload": {"scenario": {"monthly_deposit": 100.5}},
            },
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/scenarios",
            json={
                "section": "incomes",
                "name": "nested-float",
                "payload": {"levers": [{"amount": 2.5}]},
            },
        ).status_code
        == 422
    )

    # Payloads over 8192 bytes are rejected.
    assert (
        client.post(
            "/api/scenarios",
            json={
                "section": "incomes",
                "name": "huge",
                "payload": {"notes": "x" * 9000},
            },
        ).status_code
        == 422
    )

    # A payload sent as a list instead of an object is rejected.
    assert (
        client.post(
            "/api/scenarios",
            json={"section": "incomes", "name": "list-payload", "payload": [1, 2]},
        ).status_code
        == 422
    )

    # PUT with neither name nor payload is a 400; unknown id is a 404.
    scenario = _create_scenario(client, "incomes", "target", {})
    empty_update = client.put(f"/api/scenarios/{scenario['id']}", json={})
    assert empty_update.status_code == 400, empty_update.text

    unknown_update = client.put("/api/scenarios/999999", json={"name": "ghost"})
    assert unknown_update.status_code == 404


def test_scenario_unknown_id_returns_404(client: TestClient) -> None:
    _login(client)

    assert client.put("/api/scenarios/999999", json={"name": "x"}).status_code == 404
    assert client.put("/api/scenarios/999999", json={"payload": {}}).status_code == 404
    assert client.delete("/api/scenarios/999999").status_code == 404


def test_scenario_section_limit(client: TestClient) -> None:
    _login(client)

    # 25 scenarios fit in a section; the 26th trips the guardrail with a 400.
    for index in range(25):
        response = client.post(
            "/api/scenarios",
            json={
                "section": "overall",
                "name": f"scenario-{index:02d}",
                "payload": {"index": str(index)},
            },
        )
        assert response.status_code == 201, response.text

    limit_hit = client.post(
        "/api/scenarios",
        json={"section": "overall", "name": "scenario-25", "payload": {}},
    )
    assert limit_hit.status_code == 400, limit_hit.text

    # The limit is per section: another section still accepts scenarios.
    other = client.post(
        "/api/scenarios",
        json={"section": "incomes", "name": "scenario-25", "payload": {}},
    )
    assert other.status_code == 201, other.text