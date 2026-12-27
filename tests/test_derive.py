"""Unit tests for the pure derive stage (§12.7zs).

The bucket tag + the transfer-leg pairing/algorithms run WITHOUT a session
or fixtures — the module is pure, so these tests pin the contract
directly: the pairing's sign rule, the §12.7zr complement stamps, the
surplus neutral stamp, the same-sign cross-group variant, and the bucket
derivation's bound/unbound fallbacks.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Optional

import pytest

from api.services import derive


@dataclass
class FakeRow:
    """A minimal ``derive.LegRow`` — the plan rows' shape, minus the DB."""

    category: Optional[str]
    date: date
    leg: Optional[str] = None
    leg_seeded: bool = False


@dataclass
class FakeAccount:
    """A minimal account — ``bucket_for`` only reads ``kind``."""

    kind: str


def test_plan_pairs_sign_driven_negative_consumes_positive() -> None:
    """A negative leg consumes one positive leg of the same (date, |amount|)."""
    rows = [
        FakeRow("Transfers", date(2026, 1, 2), None),  # +2629.90 (inflow)
        FakeRow("Transfers", date(2026, 1, 2), None),  # -2629.90 (outflow)
        FakeRow("Salary", date(2026, 1, 2), None),  # non-transfer: ignored
    ]
    amounts = [Decimal("2629.90"), Decimal("-2629.90"), Decimal("3519.08")]
    pairs = derive.plan_pairs(rows, amounts, frozenset({"Transfers"}))
    assert len(pairs) == 1
    # The negative leg is the outflow, the positive the inflow.
    assert pairs[0].outflow_index == 1
    assert pairs[0].inflow_index == 0


def test_plan_pairs_surplus_leg_stays_unpaired() -> None:
    """An odd-count group leaves the surplus leg unpaired."""
    rows = [
        FakeRow("Transfers", date(2026, 1, 2), None),
        FakeRow("Transfers", date(2026, 1, 2), None),
        FakeRow("Transfers", date(2026, 1, 2), None),  # surplus
    ]
    amounts = [Decimal("10.00"), Decimal("-10.00"), Decimal("-10.00")]
    pairs = derive.plan_pairs(rows, amounts, frozenset({"Transfers"}))
    # Only ONE pair forms; the second negative has no positive partner.
    assert len(pairs) == 1


def test_plan_pairs_same_sign_order_driven() -> None:
    """The cross-group variant pairs by order, not sign."""
    rows = [
        FakeRow("Transfers", date(2026, 1, 2), None),
        FakeRow("Transfers", date(2026, 1, 2), None),
    ]
    amounts = [Decimal("5.00"), Decimal("5.00")]
    pairs = derive.plan_pairs(
        rows, amounts, frozenset({"Transfers"}), same_sign=True
    )
    assert len(pairs) == 1
    assert pairs[0].outflow_index == 0
    assert pairs[0].inflow_index == 1


# ---------------------------------------------------------------------------
# §12.7zxh — the cross-account pairing preference (the statement-level
# re-pair: the savings outflow ↔ the checking inflow wins the key)
# ---------------------------------------------------------------------------


def test_cross_account_pair_plan_prefers_the_cross_account_pair() -> None:
    """A 3-member ``(date, |amount|)`` key — the checking account's own
    coincidence loses to the savings outflow ↔ checking inflow move."""
    members = [
        (Decimal("6087.02"), 1, None),  # checking inflow ("Transfer From Shares")
        (Decimal("-6087.02"), 1, None),  # checking outflow ("Paid To - Capital One")
        (Decimal("-6087.02"), 2, None),  # savings outflow ("Transfer To Checking")
    ]
    pairs = derive.cross_account_pair_plan(members)
    # The savings outflow (index 2) takes the checking inflow (index 0);
    # the same-account competitor (index 1) stays unpaired.
    assert pairs == [(2, 0)]


def test_cross_account_pair_plan_falls_back_to_same_account() -> None:
    """No cross candidate → the two legs pair regardless of accounts (the
    single-account statement's own pair — unchanged behavior)."""
    members = [
        (Decimal("-250.00"), 1, None),
        (Decimal("250.00"), 1, None),
    ]
    pairs = derive.cross_account_pair_plan(members)
    assert pairs == [(0, 1)]


def test_cross_account_pair_plan_honors_the_seeded_side() -> None:
    """A stamped/seeded direction decides the side: a POSITIVE leg stamped
    ``outflow`` is the outflow and pairs with the negative leg."""
    members = [
        (Decimal("6087.02"), 1, "outflow"),  # the user's explicit leg
        (Decimal("-6087.02"), 2, None),
    ]
    pairs = derive.cross_account_pair_plan(members)
    assert pairs == [(0, 1)]


def test_cross_account_pair_plan_each_leg_pairs_once() -> None:
    """Two outflows + one inflow: one pair forms (cross-account first),
    the second outflow stays unpaired."""
    members = [
        (Decimal("-100.00"), 1, None),  # account-1 outflow (same as the inflow)
        (Decimal("100.00"), 2, None),  # account-2 inflow
        (Decimal("-100.00"), 2, None),  # account-2 outflow (surplus)
    ]
    pairs = derive.cross_account_pair_plan(members)
    # Pass 1 pairs the cross-account outflow (index 0, account 1) with
    # the inflow (index 1, account 2); the surplus (index 2) stays out.
    assert pairs == [(0, 1)]


def test_stamp_pairs_derived_directions() -> None:
    """Unseeded legs get the derived stamp: outflow first, inflow second."""
    rows = [
        FakeRow("Transfers", date(2026, 1, 2), None),
        FakeRow("Transfers", date(2026, 1, 2), None),
    ]
    pairs = [derive.PairPlan(outflow_index=0, inflow_index=1)]
    partner = derive.stamp_pairs(rows, pairs, frozenset({"Transfers"}))
    assert rows[0].leg == "outflow"
    assert rows[1].leg == "inflow"
    # Both directions carry the partner index.
    assert partner == {0: 1, 1: 0}


def test_stamp_pairs_seeded_leg_keeps_direction_partner_complements() -> None:
    """§12.7zr: a seeded leg KEEPS its direction; the unseeded partner
    receives the pair's complement — the user's choice decides the sides."""
    rows = [
        # The user's explicit choice: THIS row is the outflow leg.
        FakeRow("Transfers", date(2026, 1, 2), "outflow", leg_seeded=True),
        FakeRow("Transfers", date(2026, 1, 2), None),
    ]
    pairs = [derive.PairPlan(outflow_index=0, inflow_index=1)]
    derive.stamp_pairs(rows, pairs, frozenset({"Transfers"}))
    assert rows[0].leg == "outflow"  # the user's choice survives
    assert rows[1].leg == "inflow"  # the complement


def test_stamp_pairs_both_seeded_each_keeps_own() -> None:
    """Both legs seeded → each keeps its own direction."""
    rows = [
        FakeRow("Transfers", date(2026, 1, 2), "outflow", leg_seeded=True),
        FakeRow("Transfers", date(2026, 1, 2), "inflow", leg_seeded=True),
    ]
    pairs = [derive.PairPlan(outflow_index=0, inflow_index=1)]
    derive.stamp_pairs(rows, pairs, frozenset({"Transfers"}))
    assert rows[0].leg == "outflow"
    assert rows[1].leg == "inflow"


def test_stamp_pairs_surplus_transfer_leg_neutral() -> None:
    """An unpaired transfer leg with no leg takes the neutral stamp."""
    rows = [FakeRow("Transfers", date(2026, 1, 2), None)]
    derive.stamp_pairs(rows, [], frozenset({"Transfers"}))
    assert rows[0].leg == "transfer"


def test_stamp_pairs_surplus_leg_keeps_an_existing_stamp() -> None:
    """A surplus leg that already carries a leg (the user's or a group
    plan's) keeps it — the neutral stamp only fills nulls."""
    rows = [FakeRow("Transfers", date(2026, 1, 2), "transfer")]
    derive.stamp_pairs(rows, [], frozenset({"Transfers"}))
    assert rows[0].leg == "transfer"


def test_complement() -> None:
    """outflow ↔ inflow; transfer has no complement."""
    assert derive.complement("outflow") == "inflow"
    assert derive.complement("inflow") == "outflow"
    assert derive.complement("transfer") is None


def test_bucket_for_bound_account_is_sign_druthful() -> None:
    """A bound account's kind + the row's sign decide the bucket."""
    account = FakeAccount(kind="savings")
    assert derive.bucket_for(account, Decimal("100.00"), "payment") == "deposit"
    assert derive.bucket_for(account, Decimal("-100.00"), "deposit") == "payment"


def test_bucket_for_unbound_falls_back_to_the_category_bucket() -> None:
    """Unbound: the category's own bucket (null when nothing identifies)."""
    assert derive.bucket_for(None, Decimal("100.00"), "deposit") == "deposit"
    assert derive.bucket_for(None, Decimal("-100.00"), None) is None


@pytest.mark.parametrize(
    ("leg", "expected"),
    [("outflow", "inflow"), ("inflow", "outflow"), ("transfer", None)],
)
def test_complement_parametrized(leg: str, expected: Optional[str]) -> None:
    assert derive.complement(leg) == expected


class FakeSource:
    """A minimal income source — ``source_for`` only reads ``name``/``id``."""

    def __init__(self, source_id: int, name: str) -> None:
        self.id = source_id
        self.name = name


def test_source_for_matches_the_family_label() -> None:
    """§12.7zu: a positive non-transfer row whose family label matches an
    existing source claims it — the §12.7zk normalization strips the
    statement boilerplate, the digit tokens and the trailing role tokens."""
    sources = [FakeSource(1, "Assurecare")]
    assert (
        derive.source_for(
            "Deposit - ACH Paid From 81581 Assurecare Payroll 01Afd1",
            "Salary",
            Decimal("3519.08"),
            frozenset({"Transfers"}),
            sources,
        )
        == 1
    )


def test_source_for_is_case_insensitive_and_whitespace_tolerant() -> None:
    """The match is the family label's title-case against the source
    name's title-case — case and whitespace never matter."""
    sources = [FakeSource(2, " infosys limited ")]
    assert (
        derive.source_for(
            "Deposit - ACH Paid From Infosys Limited Payroll 01Afd1",
            "Salary",
            Decimal("2600.00"),
            frozenset({"Transfers"}),
            sources,
        )
        == 2
    )


def test_source_for_skips_payments() -> None:
    """A source is a SOURCE OF INCOME: a NEGATIVE row never claims one
    (the sign is the guard). A transfer-category row whose description
    matches a source family DOES claim it — the category is a suggestion,
    not a verdict on where the money came from (the bank preview shows
    the derived source for an "ACH"-labelled payroll row)."""
    sources = [FakeSource(3, "Acme Corp")]
    transfers = frozenset({"Transfers"})
    assert (
        derive.source_for(
            "Deposit - ACH Paid From 81581 Acme Corp Payroll 01Afd1",
            "Transfers",
            Decimal("100.00"),
            transfers,
            sources,
        )
        == 3
    )
    assert (
        derive.source_for(
            "Deposit - ACH Paid From 81581 Acme Corp Payroll 01Afd1",
            "Salary",
            Decimal("-100.00"),
            transfers,
            sources,
        )
        is None
    )


def test_source_for_returns_none_when_no_source_matches() -> None:
    """No matching source → Unassigned (the caller keeps the row null)."""
    sources = [FakeSource(4, "Assurecare")]
    assert (
        derive.source_for("COFFEE SHOP", "Food & Dining", Decimal("-4.50"), frozenset(), sources)
        is None
    )
    assert (
        derive.source_for("GROCERY MART", "Food & Dining", Decimal("-60.00"), frozenset(), sources)
        is None
    )


def test_source_for_returns_none_on_an_empty_description() -> None:
    """An empty description normalizes to no label → Unassigned."""
    assert (
        derive.source_for("   ", "Salary", Decimal("100.00"), frozenset(), [FakeSource(5, "X")])
        is None
    )


def test_source_for_refund_category_claims_the_refund_source() -> None:
    """§12.7zxm: the category-based claim — a row filed under the Refund
    category claims the seeded "Refund" source, EITHER SIGN (the refund
    sink is sign-agnostic income-side, so the negative export shape still
    claims it). The description match runs first (positive rows only): a
    refund row whose description names another source family keeps that
    binding."""
    sources = [FakeSource(6, "Refund"), FakeSource(7, "Assurecare")]
    transfers = frozenset({"Transfers"})
    # A POSITIVE refund row (the deposit shape the user described).
    assert (
        derive.source_for(
            "PURCHASE ADJUSTMENT", "Refund", Decimal("12.50"), transfers, sources
        )
        == 6
    )
    # A NEGATIVE refund row — the sign guard bypassed for the category.
    assert (
        derive.source_for(
            "AMZ*Woot LLC", "Refund", Decimal("-8.00"), transfers, sources
        )
        == 6
    )
    # The description match wins over the category claim.
    assert (
        derive.source_for(
            "Deposit - ACH Paid From 81581 Assurecare Payroll",
            "Refund",
            Decimal("100.00"),
            transfers,
            sources,
        )
        == 7
    )
    # No refund source loaded → Unassigned (the caller keeps the row null).
    assert (
        derive.source_for(
            "PURCHASE ADJUSTMENT", "Refund", Decimal("-12.50"), transfers,
            [FakeSource(7, "Assurecare")],
        )
        is None
    )
