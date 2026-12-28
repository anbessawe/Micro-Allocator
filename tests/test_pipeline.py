"""§12.7zzz: the import pipeline's stage spine — unit pins.

The ``api/pipeline`` package is the import pipeline's stage map:
``identity`` (step 5 — the label→account chain, ONE home), ``classify``
(step 6 — the staged-row classifier + the per-cell flag map), ``pair``
(step 7 — the pairing facade over ``api.services.derive``) and
``commit`` (step 8 — the insert facade). These pins hold each stage's
contract so the two service modules can keep delegating to it:

- the identity chain's match steps (the numbered label, the
  institution/label equality, the type-style kind label) + the
  resolve-or-create chain (reuse never duplicates; the unparsable label
  stays unbound; the auto-create warning fires on creation ONLY);
- the staged classifier's bucket/source/world derivations + the flag map
  (each flag's fix wording; a paired leg never flags the leg);
- the pairing facade re-exports ``derive``'s algorithm unchanged.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Iterator

import pytest
from sqlalchemy.orm import Session

from api.models import Account, FinancialCategory, IncomeSource
from api.pipeline import classify, identity, pair
from api.schemas import AccountCreate
from api.services import derive, accounts as accounts_service


@pytest.fixture()
def session() -> Iterator[Session]:
    """A fresh session on the shared in-memory DB (the seeded categories +
    sources the conftest's ``init_db`` pass installs)."""
    from api.database import SessionLocal, init_db
    from api.database import Base, engine

    Base.metadata.drop_all(bind=engine)
    init_db()
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _make_account(session: Session, institution: str, kind: str, number: str) -> Account:
    account = accounts_service.create_account(
        session,
        AccountCreate(
            institution=institution,
            kind=kind,  # type: ignore[arg-type]
            account_number=number,
            label=f"{institution} {kind.title()} {number}".strip(),
            is_asset=kind not in ("credit_card", "mortgage"),
        ),
    )
    return account


def _transfer_names(session: Session) -> frozenset:
    return frozenset(
        row.name
        for row in session.query(FinancialCategory).all()
        if row.is_transfer
    )


# --- step 5: the identity chain ------------------------------------------


def test_match_account_matches_by_number(session: Session) -> None:
    """The numbered label matches the existing account by normalized
    number (the strongest signal — a label the preview matched never
    duplicates at commit)."""
    _make_account(session, "Bank of America", "checking", "334028955110")
    match = identity.match_account(session, "BOA Checking - 3340 2895 5110")
    assert match is not None
    assert match.institution == "Bank of America"
    assert match.account_number == "334028955110"


def test_match_account_matches_by_institution_label(session: Session) -> None:
    """A label with no 4+ digit run matches the account whose institution
    or label equals the normalized label."""
    _make_account(session, "Capital One", "credit_card", "20261220")
    match = identity.match_account(session, "capital one")
    assert match is not None
    assert match.institution == "Capital One"


def test_match_account_matches_by_kind_label(session: Session) -> None:
    """A type-style label ("credit card") matches the first account of that
    kind — unnumbered accounts first."""
    _make_account(session, "NFCU", "checking", "")
    _make_account(session, "BOA", "credit_card", "4400660027202802")
    match = identity.match_account(session, "Credit Card")
    assert match is not None
    assert match.kind == "credit_card"


def test_match_account_returns_none_for_a_blank_label(session: Session) -> None:
    assert identity.match_account(session, "") is None
    assert identity.match_account(session, "   ") is None


def test_resolve_account_creates_and_warns(session: Session) -> None:
    """The resolve-or-create chain creates the account a parsable label
    names and warns on the CREATION (the reuse case never warns)."""
    warnings: list[str] = []
    account = identity.resolve_account(
        session, "EveryDay Checking - 7077096985", warnings=warnings
    )
    assert account is not None
    assert account.institution == "EveryDay"
    assert account.kind == "checking"
    assert account.account_number == "7077096985"
    assert any("Auto-created account" in warning for warning in warnings)
    # A second run REUSES the account — no duplicate, no warning.
    before = len(warnings)
    again = identity.resolve_account(
        session, "EveryDay Checking - 7077096985", warnings=warnings
    )
    assert again is not None and again.id == account.id
    assert len(warnings) == before


def test_resolve_account_leaves_an_unparsable_label_unbound(session: Session) -> None:
    """A label carrying no 4+ digit number and no kind keyword stays
    unbound (the escape hatch — never a guess)."""
    warnings: list[str] = []
    account = identity.resolve_account(session, "weird export", warnings=warnings)
    assert account is None
    assert warnings == []


def test_match_labels_returns_one_entry_per_label(session: Session) -> None:
    """The batch form aligns 1:1 with the labels (the statement preview's
    S1 binding)."""
    _make_account(session, "Bank of America", "checking", "334028955110")
    results = identity.match_labels(
        session, ["BOA Checking - 3340 2895 5110", "unknown thing"]
    )
    assert len(results) == 2
    assert results[0] is not None and results[0].institution == "Bank of America"
    assert results[1] is None


# --- step 6: the staged classifier ---------------------------------------


def _staged(**overrides: object) -> classify.StagedRow:
    defaults: dict = {
        "line": 1,
        "description": "X",
        "date_text": "2026-01-15",
        "amount": "-10.00",
    }
    defaults.update(overrides)
    return classify.StagedRow(**defaults)  # type: ignore[arg-type]


def test_bucket_for_delegates_to_sign_bucket(session: Session) -> None:
    """A bound account's kind + the row's sign decide the bucket (the
    shared derive stage — card deposit, checking payment)."""
    card = _make_account(session, "Capital One", "credit_card", "20261220")
    checking = _make_account(session, "BOA", "checking", "334028955110")
    assert classify.bucket_for(card, Decimal("2000.00"), None) == "deposit"
    assert classify.bucket_for(checking, Decimal("-45.67"), None) == "payment"
    # Unbound falls back to the category's own bucket; zero amount tags nothing.
    assert classify.bucket_for(None, Decimal("-45.67"), "payment") == "payment"
    assert classify.bucket_for(None, Decimal("0"), None) is None
    assert classify.bucket_for(None, None, "payment") is None


def test_classify_row_fills_bucket_source_and_flags(session: Session) -> None:
    """The classifier fills the derivations + the flag map in one pass —
    the flags derive from the same values that fill the cells."""
    card = _make_account(session, "Capital One", "credit_card", "20261220")
    sources = list(session.query(IncomeSource).all())
    transfers = _transfer_names(session)
    row = _staged(
        description="CAPITAL ONE MOBILE PYMT",
        amount="2000.00",
        category="Transfers",
        account_id=card.id,
    )
    classify.classify_row(
        row, account=card, category_bucket=None, transfer_names=transfers, sources=sources
    )
    assert row.bucket == "deposit"
    # The row is bound + bucketed; the remaining flags are the ones the
    # staged table renders as fix prompts.
    assert row.flags.get("account") is None
    assert row.flags.get("bucket") is None
    assert row.flags.get("category") is None
    # An unpaired transfer row flags the leg; an unassigned row flags the
    # source (informational).
    assert "leg" in row.flags
    assert "source" in row.flags


def test_staged_flags_never_contradict_values(session: Session) -> None:
    """A filled cell never flags: a bound + bucketed + categorized row
    carries no account/category/bucket flags; a PAIRED leg never flags
    the leg."""
    row = _staged(
        category="Transfers",
        bucket="deposit",
        account_id=7,
        leg="outflow",
        leg_partner_line=2,
        source_id=3,
    )
    flags = classify.staged_flags(row, transfer_names=frozenset({"Transfers"}), paired=True)
    assert flags == {}


def test_staged_flags_wording(session: Session) -> None:
    """Each flag's value IS the human fix wording (the staged table
    renders the map directly)."""
    row = _staged(category=None, bucket=None, account_id=None, source_id=None)
    flags = classify.staged_flags(row, transfer_names=frozenset({"Transfers"}))
    assert flags == {
        "account": "Unbound — pick or create an account",
        "category": "No category — pick one",
        "bucket": "Untagged — bind an account first",
        "source": "Unassigned",
    }


def test_world_for_the_structural_precedence(session: Session) -> None:
    """The backend's world derivation — the same structural-first order
    the frontend's ``deriveDestination`` renders (§12.7zzz's card-family
    split included)."""
    card = _make_account(session, "Capital One", "credit_card", "20261220")
    mortgage = _make_account(session, "NewRez", "mortgage", "555")
    transfers = frozenset({"Transfers"})
    # 1. the loan bucket wins first.
    assert classify.world_for("Transfers", Decimal("2000.00"), "loan", None, transfers) == "Loans"
    # 3. a mortgage-bound row is mortgage-world whatever the category.
    assert (
        classify.world_for("Groceries", Decimal("-100.00"), "payment", mortgage, transfers)
        == "Mortgages"
    )
    # 4. the card family split: the transfer-family positives → Loans;
    #    the refund family (a non-transfer positive) → Refunds.
    assert (
        classify.world_for("Transfers", Decimal("2000.00"), "deposit", card, transfers)
        == "Loans"
    )
    assert (
        classify.world_for("Merchandise", Decimal("25.91"), "deposit", card, transfers)
        == "Refunds"
    )
    # 5. the legacy category names.
    assert classify.world_for("Debt Payments", Decimal("-900.00"), None, None, transfers) == "Loans"
    assert classify.world_for("Refund", Decimal("450.00"), None, None, transfers) == "Refunds"
    # 6. the sign split.
    assert classify.world_for("Groceries", Decimal("-45.67"), None, None, transfers) == "Payments"
    assert classify.world_for("Salary", Decimal("2500.00"), None, None, transfers) == "Incomes"


# --- step 7: the pairing facade -------------------------------------------


def test_pair_facade_reexports_the_derive_algorithm() -> None:
    """The facade's names ARE ``derive``'s — one algorithm, one entry
    point (no behavior lives in the facade)."""
    assert pair.plan_pairs is derive.plan_pairs
    assert pair.stamp_pairs is derive.stamp_pairs
    assert pair.link_pairs is derive.link_pairs
    assert pair.cross_account_pair_plan is derive.cross_account_pair_plan
    assert pair.PairPlan is derive.PairPlan


def test_plan_pairs_still_pairs(session: Session) -> None:
    """The facade's pairing runs the same sign-driven algorithm (a
    negative leg consumes a positive leg of the same date + amount)."""
    rows = [
        _staged(description="OUT", amount="-100.00", category="Transfers"),
        _staged(description="IN", amount="100.00", category="Transfers"),
    ]
    amounts = [Decimal(row.amount) for row in rows]
    pairs = pair.plan_pairs(rows, amounts, frozenset({"Transfers"}))
    assert len(pairs) == 1
    assert pairs[0].outflow_index == 0
    assert pairs[0].inflow_index == 1
