"""The category policy rule engine (specs/category_policy_spec.md slice A).

One declarative vocabulary that **defines what a category IS** — income,
payment, transfer or refund (sign-agnostic) — and the one lookup that
replaces the scattered ``is_income``/``is_transfer``/``sign_agnostic``
queries across the services. Slice A is a PURE REFACTOR: the policy is
computed from the existing ``FinancialCategory`` columns (no new
migration), and the sign semantics are unchanged — the existing test
suite is the behavior pin.

The vocabulary (per category):

| ``kind``     | columns                    | ``accepts_either_sign`` | ``accepts_allocations`` |
|--------------|----------------------------|-------------------------|-------------------------|
| ``income``   | ``is_income=True``         | no (positive only)      | yes                     |
| ``payment``  | ``is_income=False``        | no (negative only)      | no                      |
| ``transfer`` | ``is_transfer=True``       | yes                     | no                      |
| ``refund``   | ``sign_agnostic=True``     | yes                     | no                      |

(transfer and refund are mutually exclusive per the model's contract; a
row carrying both flags reads as ``transfer`` — the stronger exclusion.)

Spec slice B (the per-section ``app_settings`` overrides) and slice C
(the policy-aware frontend Selects) are queued; this module stays the
single place they hook into.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Literal, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from api.models import FinancialCategory

#: The four policy kinds — the spec's vocabulary.
PolicyKind = Literal["income", "payment", "transfer", "refund"]


@dataclass(frozen=True)
class CategoryPolicy:
    """One category's derived policy (the spec's ``CategoryPolicy``).

    Computed from the model's sign-class columns; ``accepts_either_sign``
    carries the S2/§12.7c "transfer or sign-agnostic" rule as ONE
    boolean, and ``accepts_allocations`` the S4 income-only rule.
    """

    name: str
    kind: PolicyKind
    #: True for transfer + refund categories (either sign validates).
    accepts_either_sign: bool
    #: True ONLY for income categories (allocations are income slices).
    accepts_allocations: bool


def policy_for(kind: PolicyKind, name: str) -> CategoryPolicy:
    """Build one policy from the spec's vocabulary table."""
    return CategoryPolicy(
        name=name,
        kind=kind,
        accepts_either_sign=kind in ("transfer", "refund"),
        accepts_allocations=kind == "income",
    )


def derive_policy(name: str, *, is_income: bool, is_transfer: bool, sign_agnostic: bool) -> CategoryPolicy:
    """Derive one category's policy from its three sign-class flags.

    ``is_transfer`` wins when both transfer and sign-agnostic are set
    (the model treats them as mutually exclusive; the stronger exclusion
    — leaving the income/payment reports — is the safer read).
    """
    if is_transfer:
        return policy_for("transfer", name)
    if sign_agnostic:
        return policy_for("refund", name)
    return policy_for("income" if is_income else "payment", name)


def load_policies(db: Session) -> Dict[str, CategoryPolicy]:
    """Every category's policy, keyed by name (one query).

    The callers looping over many rows (the import preview) load this
    ONCE and pass it down; single-row callers use :func:`policy_lookup`.
    """
    rows = db.scalars(select(FinancialCategory)).all()
    return {
        str(row.name): derive_policy(
            str(row.name),
            is_income=bool(row.is_income),
            is_transfer=bool(row.is_transfer),
            sign_agnostic=bool(row.sign_agnostic),
        )
        for row in rows
    }


def policy_lookup(db: Session, name: str) -> Optional[CategoryPolicy]:
    """One category's policy, or ``None`` when the category is unknown.

    The ``None``-signals-missing contract the callers rely on (the
    "Unknown category" 400 path) — mirrors the old ``_category_is_income``
    ``None`` return.
    """
    row = db.scalars(
        select(FinancialCategory).where(FinancialCategory.name == name)
    ).first()
    if row is None:
        return None
    return derive_policy(
        str(row.name),
        is_income=bool(row.is_income),
        is_transfer=bool(row.is_transfer),
        sign_agnostic=bool(row.sign_agnostic),
    )


def transfer_names(db: Session) -> frozenset:
    """The names of every ``is_transfer`` category (the sign-compat set).

    Same query contract as the old ``_transfer_categories`` helpers.
    """
    return frozenset(
        str(name)
        for name in db.scalars(
            select(FinancialCategory.name).where(
                FinancialCategory.is_transfer.is_(True)
            )
        ).all()
    )


def sign_agnostic_names(db: Session) -> frozenset:
    """The names of every ``sign_agnostic`` category (§12.7c: Refund et al.)."""
    return frozenset(
        str(name)
        for name in db.scalars(
            select(FinancialCategory.name).where(
                FinancialCategory.sign_agnostic.is_(True)
            )
        ).all()
    )


def either_sign_names(db: Session) -> frozenset:
    """The names of every category that accepts EITHER sign.

    The union of the transfer and sign-agnostic sets — the one set the
    spec's ``compatible()`` gate consults.
    """
    return transfer_names(db) | sign_agnostic_names(db)


def sign_compatible(policy: CategoryPolicy, row_is_income: bool) -> bool:
    """The spec's ``compatible()`` gate: does the policy accept the row?

    Transfer + refund categories accept both signs; income categories
    accept positive rows; payment categories accept negative rows.
    """
    if policy.accepts_either_sign:
        return True
    return policy.accepts_allocations == row_is_income
