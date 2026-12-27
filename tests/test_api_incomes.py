"""API integration tests for the S4 incomes rehaul (gross-to-net).

Covers ``/api/incomes`` — sources CRUD, the editable allocation
vocabulary and the waterfall report — plus the tracker wiring
(``TransactionCreate.source_id``/``allocations``, delete/revert cascade
cleanup and the income-report allocation surfacing). Runs against the
shared in-memory SQLite database.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from fastapi.testclient import TestClient

from api import models
from api.database import SessionLocal
from tests.support import login as _login

SOURCES_URL = "/api/incomes/sources"
ALLOCATIONS_URL = "/api/incomes/allocations"
WATERFALL_URL = "/api/incomes/waterfall"


def _create_transaction(
    client: TestClient,
    *,
    description: str,
    amount: str,
    category: str = "Salary",
    **overrides: object,
) -> dict:
    body: dict = {
        "date": "2026-12-15T00:00:00",
        "description": description,
        "amount": amount,
        "category": category,
    }
    body.update(overrides)
    response = client.post("/api/tracker/transactions", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def _create_source(client: TestClient, name: str, kind: str = "w2_employer") -> dict:
    response = client.post(SOURCES_URL, json={"name": name, "kind": kind})
    assert response.status_code == 201, response.text
    return response.json()


# ---------------------------------------------------------------------------
# Auth + sources CRUD
# ---------------------------------------------------------------------------


def test_income_endpoints_require_auth(client: TestClient) -> None:
    assert client.get(SOURCES_URL).status_code == 401
    assert client.get(ALLOCATIONS_URL).status_code == 401
    assert client.get(WATERFALL_URL).status_code == 401


def test_sources_crud_round_trip(client: TestClient) -> None:
    _login(client)
    # §12.7zxm: a fresh DB carries the seeded "Refund" source — the
    # create flow starts from that one baseline.
    seeded = client.get(SOURCES_URL).json()["sources"]
    assert len(seeded) == 1
    assert seeded[0]["name"] == "Refund"
    assert seeded[0]["kind"] == "refund"

    source = _create_source(client, "ACME Corp")
    assert source["name"] == "ACME Corp"
    assert source["kind"] == "w2_employer"
    assert source["notes"] == ""

    # Case-insensitive duplicate name collides (409).
    duplicate = client.post(SOURCES_URL, json={"name": "acme corp", "kind": "other"})
    assert duplicate.status_code == 409
    assert "already exists" in duplicate.json()["detail"]

    # Blank name is rejected (400).
    blank = client.post(SOURCES_URL, json={"name": "   ", "kind": "other"})
    assert blank.status_code == 400

    # Update re-knocks and renames.
    updated = client.put(
        f"{SOURCES_URL}/{source['id']}",
        json={"name": "ACME Corp Inc", "kind": "personal", "notes": "primary employer"},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["name"] == "ACME Corp Inc"
    assert updated.json()["kind"] == "personal"
    assert updated.json()["notes"] == "primary employer"

    # Unknown id on update is a 404.
    missing = client.put(
        f"{SOURCES_URL}/999",
        json={"name": "Ghost", "kind": "other"},
    )
    assert missing.status_code == 404

    # Delete round-trips; the second delete is a 404.
    assert client.delete(f"{SOURCES_URL}/{source['id']}").json() == {"deleted": True}
    assert client.delete(f"{SOURCES_URL}/{source['id']}").status_code == 404


def test_delete_source_unbinds_its_transactions(
    client: TestClient,
) -> None:
    """§12.7zt: ``transactions.source_id`` has no ON DELETE behavior —
    deleting a source with bound rows used to raise an FK IntegrityError
    (a 500 in prod). The delete now unbinds first: the rows fall back to
    Unassigned and the family re-appears in the suggestions."""
    _login(client)
    source = _create_source(client, "ACME Corp")
    _unassigned_transaction(
        client, description="ACME CORP PAYROLL", amount="100.00"
    )
    bind = client.put(
        f"{SOURCES_URL}/{source['id']}/bind",
        json={"description_contains": "ACME"},
    )
    assert bind.json()["bound"] == 1

    deleted = client.delete(f"{SOURCES_URL}/{source['id']}")
    assert deleted.status_code == 200, deleted.text
    assert deleted.json() == {"deleted": True}

    # The rows are unbound again: they re-appear as a suggestion family
    # (the family label strips the trailing PAYROLL role token).
    suggestions = client.get(SUGGESTIONS_URL).json()["suggestions"]
    assert [item["name"] for item in suggestions] == ["Acme Corp"]
    # §12.7zxm: the seeded Refund source survives the delete — only the
    # user's ACME row was removed.
    remaining = client.get(SOURCES_URL).json()["sources"]
    assert [row["name"] for row in remaining] == ["Refund"]


def test_source_kinds_accept_the_full_vocabulary(client: TestClient) -> None:
    """§5.1: the income-source kinds cover the IRS income categories —
    wage employers, self-employed/gig work, investments, retirement,
    rents, benefits, personal and the catch-alls."""
    from api.schemas import INCOME_SOURCE_KINDS

    _login(client)
    for index, kind in enumerate(INCOME_SOURCE_KINDS):
        response = client.post(
            SOURCES_URL, json={"name": f"Source {index}", "kind": kind}
        )
        assert response.status_code == 201, response.text
        assert response.json()["kind"] == kind

    # An unknown kind is a 422.
    bogus = client.post(SOURCES_URL, json={"name": "Bogus", "kind": "brokerage"})
    assert bogus.status_code == 422

    # The re-knock path accepts every kind too.
    first = client.get(SOURCES_URL).json()["sources"][-1]
    updated = client.put(
        f"{SOURCES_URL}/{first['id']}",
        json={"name": first["name"], "kind": "investments", "notes": ""},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["kind"] == "investments"


# ---------------------------------------------------------------------------
# Allocation vocabulary (KVState-backed, D12)
# ---------------------------------------------------------------------------


def test_allocation_vocabulary_seeded_and_editable(client: TestClient) -> None:
    _login(client)
    seeded = client.get(ALLOCATIONS_URL).json()
    assert seeded["allocations"] == ["401k", "Healthcare", "Deferred Comp", "Garnishment", "Taxes"]

    # Add + case-insensitive duplicate collision.
    added = client.post(ALLOCATIONS_URL, json={"allocation": "Bonus Withholding"})
    assert added.status_code == 200, added.text
    assert "Bonus Withholding" in added.json()["allocations"]
    duplicate = client.post(ALLOCATIONS_URL, json={"allocation": "bonus withholding"})
    assert duplicate.status_code == 409

    # Remove is case-insensitive; unknown names are a 400.
    removed = client.delete(ALLOCATIONS_URL + "/Bonus Withholding")
    assert removed.status_code == 200
    assert "Bonus Withholding" not in removed.json()["allocations"]
    unknown = client.delete(ALLOCATIONS_URL + "/Nope")
    assert unknown.status_code == 400


# ---------------------------------------------------------------------------
# Transaction wiring: source_id + allocations
# ---------------------------------------------------------------------------


def test_transaction_source_and_allocations_round_trip(client: TestClient) -> None:
    _login(client)
    source = _create_source(client, "ACME Corp")
    transaction = _create_transaction(
        client,
        description="PAYROLL",
        amount="5000.00",
        source_id=source["id"],
        allocations=[
            {"allocation": "401k", "amount": "500.00"},
            {"allocation": "Taxes", "amount": "1200.00"},
        ],
    )
    assert transaction["source_id"] == source["id"]

    # The income report surfaces the persisted allocation slices.
    report = client.get("/api/incomes/report?days=90").json()
    assert report["allocations_by_transaction"][str(transaction["id"])] == [
        {"allocation": "401k", "amount": "500.00"},
        {"allocation": "Taxes", "amount": "1200.00"},
    ]

    # Deleting the transaction cascades its allocation rows away.
    assert client.delete(f"/api/tracker/transactions/{transaction['id']}").status_code == 200
    assert client.get("/api/incomes/report?days=90").json()["allocations_by_transaction"] == {}


def test_transaction_allocation_validation_errors(client: TestClient) -> None:
    _login(client)

    # Unknown allocation name is rejected (400).
    unknown = client.post(
        "/api/tracker/transactions",
        json={
            "date": "2026-12-15T00:00:00",
            "description": "PAYROLL",
            "amount": "100.00",
            "category": "Salary",
            "allocations": [{"allocation": "Nope", "amount": "10.00"}],
        },
    )
    assert unknown.status_code == 400
    assert "Unknown allocation" in unknown.json()["detail"]

    # Allocations on a payment transaction are rejected (income only).
    payment = client.post(
        "/api/tracker/transactions",
        json={
            "date": "2026-12-15T00:00:00",
            "description": "RENT",
            "amount": "-900.00",
            "category": "Housing",
            "allocations": [{"allocation": "Taxes", "amount": "10.00"}],
        },
    )
    assert payment.status_code == 400
    assert "only valid on income transactions" in payment.json()["detail"]

    # An allocation larger than the transaction amount is rejected.
    too_big = client.post(
        "/api/tracker/transactions",
        json={
            "date": "2026-12-15T00:00:00",
            "description": "PAYROLL",
            "amount": "100.00",
            "category": "Salary",
            "allocations": [{"allocation": "Taxes", "amount": "150.00"}],
        },
    )
    assert too_big.status_code == 400
    assert "exceeds the transaction amount" in too_big.json()["detail"]

    # Duplicate allocation names are rejected.
    duplicate = client.post(
        "/api/tracker/transactions",
        json={
            "date": "2026-12-15T00:00:00",
            "description": "PAYROLL",
            "amount": "100.00",
            "category": "Salary",
            "allocations": [
                {"allocation": "Taxes", "amount": "10.00"},
                {"allocation": "taxes", "amount": "5.00"},
            ],
        },
    )
    assert duplicate.status_code == 400
    assert "Duplicate allocation" in duplicate.json()["detail"]

    # Unknown source id is rejected.
    missing_source = client.post(
        "/api/tracker/transactions",
        json={
            "date": "2026-12-15T00:00:00",
            "description": "PAYROLL",
            "amount": "100.00",
            "category": "Salary",
            "source_id": 999,
        },
    )
    assert missing_source.status_code == 400
    assert "Unknown income source" in missing_source.json()["detail"]


def test_import_revert_cascades_allocations(client: TestClient) -> None:
    _login(client)
    # Commit a CSV import whose income row carries no allocations (imports
    # bind accounts/sources, not slices), then attach one manually and
    # revert — the manual slice dies with the batch.
    commit = client.post(
        "/api/imports/commit",
        json={
            "filename": "payroll.csv",
            "rows": [
                {
                    "line": 1,
                    "date": "2026-12-15",
                    "description": "PAYROLL",
                    "amount": "2500.00",
                    "category": "Salary",
                }
            ],
        },
    )
    assert commit.status_code == 201, commit.text
    result = commit.json()
    assert result["imported"] == 1

    # Attach an allocation slice to the imported row, then revert the batch.
    transaction_id = result["transaction_ids"][0]
    attached = client.put(
        f"/api/tracker/transactions/{transaction_id}/allocations",
        json=[{"allocation": "Taxes", "amount": "600.00"}],
    )
    assert attached.status_code == 200, attached.text

    reverted = client.post(f"/api/imports/batches/{result['batch_id']}/revert")
    assert reverted.status_code == 200, reverted.text
    assert client.get("/api/incomes/report?days=90").json()["allocations_by_transaction"] == {}


# ---------------------------------------------------------------------------
# Waterfall report
# ---------------------------------------------------------------------------


def test_waterfall_requires_w2_placeholder_and_empty_window(client: TestClient) -> None:
    _login(client)
    data = client.get(WATERFALL_URL).json()
    assert data["net_deposits"] == "0.00"
    assert data["allocated"] == "0.00"
    assert data["unallocated"] == "0.00"
    assert data["by_source"] == []
    assert data["by_allocation"] == []
    # D5/D12: the W-2 baseline is absent until a W-2 document exists.
    assert data["w2_baseline"] is None
    assert data["w2_issuer"] == ""
    assert data["w2_year"] is None
    assert data["deposits_vs_gross"] is None


def test_waterfall_aggregates_sources_and_allocations(client: TestClient) -> None:
    _login(client)
    employer = _create_source(client, "ACME Corp")
    _create_transaction(
        client,
        description="PAYROLL",
        amount="5000.00",
        source_id=employer["id"],
        allocations=[
            {"allocation": "401k", "amount": "500.00"},
            {"allocation": "Taxes", "amount": "1200.00"},
        ],
    )
    # An unbound deposit lands under "Unassigned".
    _create_transaction(client, description="GIFT FROM MOM", amount="100.00", category="Gifts & Inheritance")

    data = client.get(WATERFALL_URL).json()
    assert data["net_deposits"] == "5100.00"
    assert data["allocated"] == "1700.00"
    assert data["unallocated"] == "3400.00"
    by_source = {row["source"]: row["amount"] for row in data["by_source"]}
    assert by_source == {"ACME Corp": "5000.00", "Unassigned": "100.00"}
    by_allocation = {row["allocation"]: row["amount"] for row in data["by_allocation"]}
    assert by_allocation == {"401k": "500.00", "Taxes": "1200.00"}


def test_waterfall_w2_baseline_variance(client: TestClient) -> None:
    _login(client)
    _create_transaction(client, description="PAYROLL", amount="5000.00")

    this_year = date.today().year
    db = SessionLocal()
    try:
        db.add(
            models.TaxDocument(
                tax_year=this_year,
                issuer="ACME CORP",
                form_type="W-2",
                box1_wages=Decimal("90000.00"),
                source_sha256="d" * 64,
            )
        )
        db.commit()
    finally:
        db.close()

    data = client.get(WATERFALL_URL).json()
    assert data["w2_baseline"] == "90000.00"
    assert data["w2_issuer"] == "ACME CORP"
    assert data["w2_year"] == this_year
    # Variance = net deposits (window) minus the W-2 gross baseline.
    assert data["deposits_vs_gross"] == "-85000.00"


def test_waterfall_explicit_range_wins_over_days(client: TestClient) -> None:
    """§waterfall-period: the PeriodPicker's custom range (explicit
    start/end) filters the window — the trailing-days fallback must not
    leak deposits outside the selected range."""
    _login(client)
    # A deposit inside the custom range and one far outside it.
    _create_transaction(
        client,
        description="JANUARY PAYROLL",
        amount="2500.00",
        date="2026-01-15T00:00:00",
    )
    _create_transaction(
        client,
        description="OUT OF RANGE",
        amount="999.00",
        date=date.today().isoformat() + "T00:00:00",
    )

    data = client.get(
        f"{WATERFALL_URL}?start=2026-01-01&end=2026-01-31"
    ).json()
    assert data["net_deposits"] == "2500.00"
    by_source = {row["source"]: row["amount"] for row in data["by_source"]}
    assert by_source == {"Unassigned": "2500.00"}
    assert data["period_start"].startswith("2026-01-01")
    assert data["period_end"].startswith("2026-01-31")

    # The days fallback still works for callers without a range.
    fallback = client.get(f"{WATERFALL_URL}?days=1").json()
    assert fallback["net_deposits"] == "999.00"


def test_waterfall_explicit_range_validation(client: TestClient) -> None:
    """Inverted and oversized ranges are 400s (the picker's wording)."""
    _login(client)
    inverted = client.get(f"{WATERFALL_URL}?start=2026-02-01&end=2026-01-01")
    assert inverted.status_code == 400
    assert "on or before" in inverted.json()["detail"]

    oversized = client.get(
        f"{WATERFALL_URL}?start=2015-01-01&end=2026-12-23"
    )
    assert oversized.status_code == 400
    assert "3650" in oversized.json()["detail"]

def test_bind_source_wires_unbound_income_rows(client: TestClient) -> None:
    """PUT /sources/{id}/bind bulk-binds unbound income rows (the
    "income from where" wiring for already-imported deposits)."""
    _login(client)
    employer = _create_source(client, "ACME Corp")

    # Two payroll deposits land Unassigned; one negative row stays out.
    _create_transaction(client, description="PAYROLL ACH #1", amount="3500.00")
    _create_transaction(client, description="PAYROLL ACH #2", amount="3500.00")
    _create_transaction(
        client,
        description="MISC EXPENSE",
        amount="-50.00",
        category="Other Expenses",
    )
    data = client.get(WATERFALL_URL).json()
    by_source = {row["source"]: row["amount"] for row in data["by_source"]}
    assert by_source.get("Unassigned") == "7000.00"

    # Bind every unbound income row.
    bound = client.put(
        f"{SOURCES_URL}/{employer['id']}/bind",
        json={"description_contains": None},
    )
    assert bound.status_code == 200, bound.text
    assert bound.json()["bound"] == 2

    data = client.get(WATERFALL_URL).json()
    by_source = {row["source"]: row["amount"] for row in data["by_source"]}
    assert by_source == {"ACME Corp": "7000.00"}

    # The description filter narrows the bind; unknown source is a 404.
    second = _create_source(client, "OTHER EMPLOYER")
    _create_transaction(client, description="INFOSYS PAYROLL", amount="2600.00")
    filtered = client.put(
        f"{SOURCES_URL}/{second['id']}/bind",
        json={"description_contains": "infosys"},
    )
    assert filtered.status_code == 200, filtered.text
    assert filtered.json()["bound"] == 1

    missing = client.put(
        f"{SOURCES_URL}/999/bind", json={"description_contains": None}
    )
    assert missing.status_code == 404


# ---------------------------------------------------------------------------
# §12.7zk: the unassigned-income source proposals
# ---------------------------------------------------------------------------

SUGGESTIONS_URL = "/api/incomes/sources/suggestions"


def _unassigned_transaction(
    client: TestClient,
    description: str,
    amount: str,
    category: str = "Salary",
) -> dict:
    """One unbound positive income row (the proposal surface's input)."""
    return _create_transaction(
        client, description=description, amount=amount, category=category
    )


def test_source_suggestions_require_auth(client: TestClient) -> None:
    assert client.get(SUGGESTIONS_URL).status_code == 401


def test_source_suggestions_empty_when_no_unassigned_income(
    client: TestClient,
) -> None:
    _login(client)
    assert client.get(SUGGESTIONS_URL).json() == {"suggestions": []}


def test_source_suggestions_group_unassigned_income_families(
    client: TestClient,
) -> None:
    """The proposal surface: unbound positive non-transfer rows group
    into normalized families, largest first, with a kind + bind needle
    per family (the prod shape: 21x Assurecare payroll, 17x Infosys
    payroll, 10x dividends)."""
    _login(client)
    for _index in range(3):
        _unassigned_transaction(
            client,
            description="Deposit - ACH Paid From 81581 Assurecare Payroll 01Afd1",
            amount="3519.08",
        )
    for _index in range(2):
        _unassigned_transaction(
            client,
            description="Deposit - ACH Paid From Infosys Limited Payroll 01Afd1",
            amount="2600.00",
        )
    _unassigned_transaction(client, description="Dividend", amount="45.10")

    response = client.get(SUGGESTIONS_URL)
    assert response.status_code == 200, response.text
    suggestions = response.json()["suggestions"]
    # Largest family first.
    assert len(suggestions) == 3
    assert [item["row_count"] for item in suggestions] == [3, 2, 1]
    # The payroll families collapse to the employer name (digit tokens,
    # the ACH boilerplate and the trailing PAYROLL role all strip).
    assurecare = suggestions[0]
    assert assurecare["name"] == "Assurecare"
    # §12.7zt: payroll families are now salary — the deposit-bucket
    # first-class kind, not the legacy w2_employer.
    assert assurecare["kind"] == "salary"
    assert assurecare["amount"] == "10557.24"
    assert assurecare["bind_needles"] == ["ASSURECARE"]
    assert assurecare["existing_source_id"] is None
    assert len(assurecare["examples"]) == 3
    # Infosys rows (with and without the check-number shape) share one
    # family — the digit-strip normalizes both.
    infosys = suggestions[1]
    assert infosys["name"] == "Infosys Limited"
    assert infosys["kind"] == "salary"
    assert infosys["amount"] == "5200.00"
    # The dividend family is dividends (§12.7zt first-class kind).
    dividend = suggestions[2]
    assert dividend["name"] == "Dividend"
    assert dividend["kind"] == "dividends"
    assert dividend["amount"] == "45.10"


def test_source_suggestions_skip_bound_rows_and_transfers(
    client: TestClient,
) -> None:
    """Only UNBOUND positive non-transfer rows feed the proposal: a
    bound row, a transfer row and a negative row never appear."""
    _login(client)
    source = _create_source(client, "ACME Corp")
    _unassigned_transaction(client, description="BOUND PAYROLL", amount="100.00")
    # Bind one row manually — it must disappear from the surface.
    bind = client.put(
        f"{SOURCES_URL}/{source['id']}/bind",
        json={"description_contains": "bound"},
    )
    assert bind.status_code == 200, bind.text
    assert bind.json()["bound"] == 1
    # A transfer row (Transfers category) is never a source candidate.
    _unassigned_transaction(
        client, description="Transfer To Checking", amount="-50.00",
        category="Transfers",
    )
    # A negative row is a payment, not income.
    _unassigned_transaction(
        client, description="GROCERY MART", amount="-60.00",
        category="Food & Dining",
    )

    response = client.get(SUGGESTIONS_URL)
    assert response.status_code == 200, response.text
    suggestions = response.json()["suggestions"]
    # The bound row vanished; the transfer + payment never appear.
    assert suggestions == []


def test_source_suggestions_flag_an_existing_source(
    client: TestClient,
) -> None:
    """A family whose label matches an existing source carries that
    source's id — the UI can offer a plain bind instead of a create."""
    _login(client)
    existing = _create_source(client, "Assurecare", kind="w2_employer")
    _unassigned_transaction(
        client,
        description="Deposit - ACH Paid From 81581 Assurecare Payroll 01Afd1",
        amount="3519.08",
    )

    response = client.get(SUGGESTIONS_URL)
    assert response.status_code == 200, response.text
    suggestions = response.json()["suggestions"]
    assert len(suggestions) == 1
    assert suggestions[0]["name"] == "Assurecare"
    assert suggestions[0]["existing_source_id"] == existing["id"]
    # The accept path is create-or-bind + the existing bind endpoint.
    bind = client.put(
        f"{SOURCES_URL}/{existing['id']}/bind",
        json={"description_contains": suggestions[0]["bind_needles"][0]},
    )
    assert bind.status_code == 200, bind.text
    assert bind.json()["bound"] == 1


def test_source_suggestions_cap_at_twelve_families(
    client: TestClient,
) -> None:
    """Larger surfaces degrade to the top 12 families (largest first) —
    the response stays small enough for the UI to render."""
    _login(client)
    for letter in "ABCDEFGHIJKLMNO":
        _unassigned_transaction(
            client, description=f"Employer {letter}", amount="10.00"
        )
    response = client.get(SUGGESTIONS_URL)
    assert response.status_code == 200, response.text
    suggestions = response.json()["suggestions"]
    assert len(suggestions) == 12
    # Largest-first with equal counts means alphabetical — the top 12 of
    # the 15 families are A..L.
    names = [item["name"] for item in suggestions]
    assert names == [f"Employer {letter}" for letter in "ABCDEFGHIJKL"]
