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

from dataclasses import dataclass
from decimal import Decimal
from typing import Iterator, Optional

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


def test_world_for_the_pair_link_wins_over_every_signal(session: Session) -> None:
    """§12.7zzz14: the pair link (``paired=True``) files the row under
    Transfers over EVERY other signal — the audit's fork: the frontend's
    ``deriveDestination`` had the branch, the backend's did not. A paired
    leg on a mortgage-kind account, a loan-bucketed row, a card positive
    — all read Transfers once the pair exists (the Transfer row is the
    truth; nobody sums the legs)."""
    card = _make_account(session, "Capital One", "credit_card", "20261220")
    mortgage = _make_account(session, "NewRez", "mortgage", "555")
    transfers = frozenset({"Transfers"})
    assert (
        classify.world_for("Transfers", Decimal("-300.00"), "payment", mortgage, transfers, paired=True)
        == "Transfers"
    )
    assert (
        classify.world_for("Transfers", Decimal("2000.00"), "loan", None, transfers, paired=True)
        == "Loans"
    )
    assert (
        classify.world_for("Merchandise", Decimal("25.91"), "deposit", card, transfers, paired=True)
        == "Transfers"
    )
    # Unpaired: the same rows fall to the structural precedence (the
    # pair link is the ONLY thing that claims Transfers).
    assert (
        classify.world_for("Transfers", Decimal("-300.00"), "payment", mortgage, transfers)
        == "Mortgages"
    )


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


def test_stamp_cross_account_is_the_shared_repai_core() -> None:
    """§12.7zzz slice 4: the plan→stamp core BOTH statement re-pair passes
    run (the preview bridge + the dry-run process stage) — one implementation.

    The contract: the cross-account money move wins the key; the displaced
    same-account leg takes the neutral ``transfer`` stamp; a USER-SEEDED
    leg keeps its own value (``leg_seeded``); each paired row records its
    PARTNER's line (``line_of`` over the caller's vocabulary).
    """
    from api.pipeline import pair as pair_stage

    # Leg rows: a checking outflow (displaced), a checking inflow, a
    # savings outflow — one (date, abs(amount)) key, one cross-account
    # pair (the savings outflow ↔ the checking inflow).
    rows = [
        _StagedLeg(leg="outflow", leg_seeded=False, category="Transfers"),
        _StagedLeg(leg="inflow", leg_seeded=False, category="Transfers"),
        _StagedLeg(leg=None, leg_seeded=False, category="Transfers"),
    ]
    # Members align 1:1 with the rows: (amount, account identity) — the
    # first member shares the KEY with the second (same amount) but is
    # NOT the cross-account partner; the third is the savings leg.
    members = ["mem0", "mem1", "mem2"]
    pairs = pair_stage.stamp_cross_account(
        rows,
        members,
        frozenset({"Transfers"}),
        amount_of=lambda member: Decimal({"mem0": "-50.00", "mem1": "50.00", "mem2": "-50.00"}[member]),
        identity_of=lambda member: "checking" if member in ("mem0", "mem1") else "savings",
        line_of=lambda member: {"mem0": 2, "mem1": 3, "mem2": 4}[member],
    )
    assert pairs == 1
    # The displaced checking outflow: neutral stamp, NO partner line.
    assert rows[0].leg == "transfer"
    assert rows[0].leg_partner_line is None
    # The cross-account pair: the savings outflow is the OUT, the
    # checking inflow the IN — the checking inflow's partner line is the
    # savings leg's line (4), and vice versa (3).
    assert rows[2].leg == "outflow"
    assert rows[2].leg_partner_line == 3
    assert rows[1].leg == "inflow"
    assert rows[1].leg_partner_line == 4


@dataclass
class _StagedLeg:
    """The row shape ``stamp_cross_account`` stamps (a ``derive.LegRow``
    view — the tests' minimal adapter)."""

    leg: Optional[str]
    leg_seeded: bool
    category: Optional[str]
    leg_partner_line: Optional[int] = None
