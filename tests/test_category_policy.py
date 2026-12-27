"""Unit pins for the category policy rule engine (§12.7zxp).

Slice A of ``specs/category_policy_spec.md``: the four-kind vocabulary
(income/payment/transfer/refund) derived from the model's sign-class
columns, the ``compatible()`` gate, and the ``None``-signals-missing
contract. Pure unit tests — no DB session beyond the derive table.
"""

from __future__ import annotations

from api.services.category_policy import (
    derive_policy,
    policy_for,
    sign_compatible,
)


def test_derive_income_category_accepts_only_positive_rows() -> None:
    policy = derive_policy("Salary", is_income=True, is_transfer=False, sign_agnostic=False)
    assert policy.kind == "income"
    assert policy.accepts_allocations is True
    assert policy.accepts_either_sign is False
    assert sign_compatible(policy, True) is True
    assert sign_compatible(policy, False) is False


def test_derive_payment_category_accepts_only_negative_rows() -> None:
    policy = derive_policy("Groceries", is_income=False, is_transfer=False, sign_agnostic=False)
    assert policy.kind == "payment"
    assert policy.accepts_allocations is False
    assert policy.accepts_either_sign is False
    assert sign_compatible(policy, False) is True
    assert sign_compatible(policy, True) is False


def test_derive_transfer_category_accepts_either_sign() -> None:
    policy = derive_policy("Transfers", is_income=False, is_transfer=True, sign_agnostic=False)
    assert policy.kind == "transfer"
    assert policy.accepts_either_sign is True
    assert policy.accepts_allocations is False
    assert sign_compatible(policy, True) is True
    assert sign_compatible(policy, False) is True


def test_derive_refund_category_accepts_either_sign() -> None:
    policy = derive_policy("Refund", is_income=False, is_transfer=False, sign_agnostic=True)
    assert policy.kind == "refund"
    assert policy.accepts_either_sign is True
    assert policy.accepts_allocations is False
    assert sign_compatible(policy, True) is True
    assert sign_compatible(policy, False) is True


def test_derive_transfer_wins_when_both_flags_set() -> None:
    # The model treats the flags as mutually exclusive; a row carrying
    # both reads as transfer — the stronger report exclusion.
    policy = derive_policy(
        "Weird", is_income=True, is_transfer=True, sign_agnostic=True
    )
    assert policy.kind == "transfer"


def test_policy_for_vocabulary_table() -> None:
    # The spec's table verbatim: transfer/refund take either sign; only
    # income accepts allocations.
    assert policy_for("transfer", "T").accepts_either_sign is True
    assert policy_for("refund", "R").accepts_either_sign is True
    assert policy_for("income", "I").accepts_allocations is True
    assert policy_for("payment", "P").accepts_allocations is False
    assert policy_for("income", "I").accepts_either_sign is False
