"""The ledger's pure vocabulary (§12.7zzz5) — constants, tables and one
pure helper. NO database, NO services, NO pipeline imports: this module
is the vocabulary's single home, and every consumer imports FROM it.

Three families live here:

- ``KIND_LABELS`` — the generic export labels a user types when the file
  carries no account identity ("Credit Card", "Debit", "Mortgage" …) →
  the account kind they mean. Moved from ``api.pipeline.identity`` (the
  identity stage keeps using it via a re-export).
- ``CATEGORY_BUCKETS`` — the category-name → main-bucket assignment
  (``deposit`` / ``loan`` / ``payment``) the seed writes onto every
  category it knows (§12.7zo).
- ``SIGN_BUCKET`` + :func:`sign_bucket` — the account-kind → SIGN-AWARE
  transaction-bucket mapping (§12.7zq) and its pure lookup: the bound
  account's kind answers "which world", the row's sign answers "which
  direction".

Why this module exists: ``api.seed`` used to OWN these tables, which made
``api.services.derive`` import ``seed`` lazily (seed imports
``process_csv`` at module level, so a top-level import would cycle).
Moving the pure DATA out of the seed leaves seed as the INSERTER (it
imports from here and stays the seeding source) and lets ``derive`` take
a direct pure import — the seed↔derive cycle is gone and the vocabulary
is testable with zero DB.

Cycle rule: this module imports NOTHING from the app — stdlib only.
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Dict, Optional, Tuple

#: The label forms that mean "an account of this kind" — the generic
#: export labels a user types when the file carries no account identity
#: (``Credit Card``, ``Debit``, ``Mortgage`` …). Matched against an
#: account's ``kind`` (first match wins; unnumbered accounts first so the
#: generic label never binds to a specific numbered card).
#:
#: §12.7zzz5: MOVED from ``api.pipeline.identity`` — the identity stage
#: re-exports it (the match chain still reads ``KIND_LABELS`` from its
#: own module) and the vocabulary module becomes the pure home.
KIND_LABELS: Dict[str, str] = {
    "credit card": "credit_card",
    "credit": "credit_card",
    "debit": "checking",
    "checking": "checking",
    "savings": "savings",
    "mortgage": "mortgage",
    "investment": "investment",
    "employer": "employer",
}

#: Kind keywords scanned (case-insensitive) when parsing a statement
#: account label into an :class:`AccountSpec` AND when suggesting a kind
#: for a label the deterministic parser cannot read (§12.7zf's
#: ``_classify_account_type``). The order matters: the first keyword
#: found wins, so "credit card" is checked before "card" and "money
#: market" before "savings".
#:
#: §12.7zzz7: MOVED from ``api.services.accounts._ACCOUNT_KIND_KEYWORDS``
#: — the accounts service re-exports it (its D11 parser reads the same
#: table) and the identity stage's kind suggestion reads it WITHOUT
#: reaching into the accounts service's private name.
ACCOUNT_KIND_KEYWORDS: Tuple[Tuple[str, str], ...] = (
    ("credit card", "credit_card"),
    ("credit", "credit_card"),
    ("savings", "savings"),
    ("shares", "savings"),
    ("money market", "savings"),
    ("checking", "checking"),
    ("card", "credit_card"),
    ("mortgage", "mortgage"),
    ("loan", "mortgage"),
    ("investment", "investment"),
    ("brokerage", "investment"),
    ("401", "investment"),
)

#: §12.7zo + §12.7zq: the account-kind → SIGN-AWARE transaction-bucket
#: mapping — the bucket tags the row's DIRECTION inside the account world
#: (the column's own definition: deposit = money coming in, payment = money
#: going out, loan = mortgage-world servicing). One table replaces the old
#: sign-blind ``KIND_BUCKETS`` + the generic-label ``_LABEL_BUCKETS``
#: crutch: the bound account answers "which world", the row's sign answers
#: "which direction". Unbound rows fall back to their category's bucket
#: (the only data-driven layer left).
#:
#: Transfers are the one double-tagged event (a checking outflow leg tags
#: ``payment`` while the savings inflow leg tags ``deposit``) — correct
#: per-leg; the Transfer ROW carries the pairing, so nobody sums the legs.
#:
#: §12.7zzz5: MOVED from ``api.seed`` — the seed keeps importing it (the
#: backfills re-tag through the classify stage) and ``derive`` takes the
#: direct pure import (its lazy ``api.seed`` import is gone).
SIGN_BUCKET: Dict[str, Dict[str, str]] = {
    "checking": {"+": "deposit", "-": "payment"},
    "savings": {"+": "deposit", "-": "payment"},
    "credit_card": {"+": "deposit", "-": "payment"},
    "mortgage": {"+": "deposit", "-": "loan"},
    "investment": {"+": "deposit", "-": "payment"},
    "employer": {"+": "deposit", "-": "payment"},
    "other": {"+": "deposit", "-": "payment"},
}

#: §12.7zo: the category-name → main-bucket assignment the seed writes
#: onto every category it knows (``deposit`` — money coming in, ``loan`` —
#: debt servicing, ``payment`` — everything else incl. the sign-agnostic
#: ``Transfers`` and the cash withdrawals). A user-created category keeps
#: whatever bucket it has; a seeded name always lands on the table's
#: bucket. Idempotent: ``seed_defaults`` is the writer.
#:
#: §12.7zzz5: MOVED from ``api.seed``.
CATEGORY_BUCKETS: Dict[str, str] = {
    # --- deposit (income side) -----------------------------------------
    "Salary": "deposit",
    "Retirement": "deposit",
    "Bonus": "deposit",
    "Freelance / Contract": "deposit",
    "Rental Income": "deposit",
    "Dividends & Interest": "deposit",
    "Side Business": "deposit",
    "Gifts & Inheritance": "deposit",
    "Other Income": "deposit",
    # The refund sink is income-side by design (§12.7c) — a deposit.
    "Refund": "deposit",
    # --- loan (debt servicing) ------------------------------------------
    "Mortgage": "loan",
    "Debt Payments": "loan",
    # --- payment (everything else) --------------------------------------
    "Housing": "payment",
    "Child Support": "payment",
    "Groceries": "payment",
    "Clothing": "payment",
    "Kids": "payment",
    "Shopping": "payment",
    "Subscriptions": "payment",
    "Travel": "payment",
    "Bank Fees": "payment",
    "Food & Dining": "payment",
    "Transportation": "payment",
    "Insurance": "payment",
    "Entertainment": "payment",
    "Utilities": "payment",
    "Personal Care": "payment",
    "Healthcare": "payment",
    "Taxes": "payment",
    "Other Expenses": "payment",
    "Merchandise": "payment",
    "Gas/Automotive": "payment",
    "Fee/Interest Charge": "payment",
    "Other Services": "payment",
    "Phone/Cable": "payment",
    "Internet": "payment",
    "Uncategorized": "payment",
    "Withdrawals": "payment",
    # Sign-agnostic internal movement — not a deposit.
    "Transfers": "payment",
}


def sign_bucket(kind: str, amount: Decimal) -> Optional[str]:
    """The direction-truthful bucket tag for one row (§12.7zq).

    Pure and deterministic: the account kind's world + the row's sign
    decide the bucket (``SIGN_BUCKET``); an unknown kind falls through to
    ``None`` (the caller applies its own fallback — the category's bucket
    for unbound rows, null when nothing identifies a bucket). Shared by
    the import-time tag (:func:`api.services.derive.bucket_for` — the
    spine's classify stage delegates to it) and the legacy-row backfills
    (which re-run it through :func:`api.pipeline.classify.bucket_for`,
    §12.7zzz slice 4) so the paths can never drift.
    """
    world = SIGN_BUCKET.get(kind)
    if world is None:
        return None
    return world["+" if amount > 0 else "-"]


#: §12.7zzz5: the label-normalization family — MOVED from
#: ``api.services.process_csv`` (the pure functions + their two constants).
#: ``api.seed`` imported ``category_alias_key`` from the CSV module at
#: module level (the seed's only service dependency); with the family in
#: the vocabulary module the seed imports pure data and the cycle story
#: simplifies to ONE direction (the services import the vocabulary).
_NON_ALNUM = re.compile(r"[^a-z0-9]+")

#: The stopwords the label normalizer drops (``"Food & Dining"`` →
#: ``"food dining"`` — the conjunctions carry no identity).
CATEGORY_STOPWORDS = frozenset({"and", "the", "of", "a", "an"})


def normalize_category_label(value: str) -> str:
    """Normalize a bank/app category label into a comparison token string.

    Lowercase → every non-alphanumeric run becomes one space → drop the
    stopwords ``{and, the, of, a, an}`` → collapse/strip spaces. Pure and
    deterministic: ``"Food & Dining"`` and ``"food dining"`` both normalize
    to ``"food dining"``.
    """
    lowered = value.lower()
    tokens = [token for token in _NON_ALNUM.sub(" ", lowered).split() if token]
    kept = [token for token in tokens if token not in CATEGORY_STOPWORDS]
    return " ".join(kept)


def squash_label(value: str) -> str:
    """Join the normalized tokens of a label with no spaces.

    Lets squashed equality catch ``"Health Care" == "Healthcare"``.
    """
    return "".join(normalize_category_label(value).split())


def category_alias_key(value: str) -> str:
    """Deterministic alias slug: normalized tokens joined with ``"-"``.

    ``"Payment/Credit"`` becomes ``"payment-credit"``. The same label always
    produces the same key, so the alias store upserts by this slug.
    """
    return "-".join(normalize_category_label(value).split())


__all__ = [
    "CATEGORY_BUCKETS",
    "CATEGORY_STOPWORDS",
    "KIND_LABELS",
    "SIGN_BUCKET",
    "category_alias_key",
    "normalize_category_label",
    "sign_bucket",
    "squash_label",
]
