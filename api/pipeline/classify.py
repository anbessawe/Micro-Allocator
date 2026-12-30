"""Step 6 — the classification stage's shared derivations (§12.7zzz spine).

The deterministic classification every import path shares: the category
chain's OUTPUT (the caller resolves it through its own loader —
``process_csv._suggest_category``) plus the derivations the pipeline owns
outright:

- :func:`bucket_for` — the bucket tag (delegates to
  :func:`api.services.derive.bucket_for` — ``sign_bucket`` over the bound
  account's kind + the row's sign; the category's own bucket the
  unbound fallback);
- :func:`world_for` — the row's WORLD (the tab membership): the
  structural-first precedence table, ONE home for the backend side of the
  same order ``frontend/src/lib/transactions.ts``'s ``deriveDestination``
  renders (loan bucket → pair link → mortgage kind → the card-family
  split → the transfer gate → the legacy names → the sign split).

:func:`staged_flags` builds the per-cell FLAG map the review grids render
— each flag answers "what is missing, and what fixes it":

- ``account`` — the row carries no binding ("pick or create an account");
- ``category`` — no category resolved ("pick a category");
- ``bucket`` — nothing identified a bucket ("bind an account first");
- ``leg`` — a transfer-category row the pairing never paired ("the
  counterpart leg is missing");
- ``source`` — the row sources nothing ("unassigned").

The flags derive FROM the same values that fill the cells (one function
decides "filled" and "flagged"), so a flag can never contradict a value.

The pipeline's unit of work is NOT a shape that lives here: the ONE row
shape is :class:`api.services.process_csv._PlannedRow` — the plan row the
preview, the process dry-run and the commit all read (slice 23 killed the
duplicate staged-row shape; every derivation is computed exactly once).
See that class's docstring for the stage contract (raw → resolved →
derived → inserted, mirroring the master ``transactions`` table).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Dict, Optional, Protocol

from api.models import Account
from api.services import derive


class FlaggedRow(Protocol):
    """The row shape :func:`staged_flags` reads — a structural view.

    Slice 23: the flag gate reads the PREVIEW draft (``_PreviewDraft``)
    directly; the plan row (``_PlannedRow``) satisfies the same contract
    through its own fields. One gate, any row shape that carries the five
    cells it flags — no dedicated dataclass needed.
    """

    #: The accounts row the row binds to (None = unbound).
    account_id: Optional[int]
    #: The resolved category name (None when the chain resolved nothing).
    category: Optional[str]
    #: The bucket tag the commit would stamp (None = untagged).
    bucket: Optional[str]
    #: The partner line of this row's transfer pair (None = unpaired).
    leg_partner_line: Optional[int]
    #: The income source the row binds to (None = Unassigned).
    source_id: Optional[int]


def bucket_for(
    account: Optional[Account],
    amount: Optional[Decimal],
    category_bucket: Optional[str],
) -> Optional[str]:
    """The bucket tag for one staged row (the shared derive stage).

    Delegates to :func:`api.services.derive.bucket_for` — a bound
    account's kind + the row's sign decide the bucket (``SIGN_BUCKET``),
    the unbound row falls back to its category's own bucket, ``None`` when
    nothing identifies a bucket. A zero/unparseable amount tags nothing.
    """
    if amount is None:
        return None
    return derive.bucket_for(account, amount, category_bucket)


def world_for(
    category: Optional[str],
    amount: Optional[Decimal],
    bucket: Optional[str],
    account: Optional[Account],
    transfer_names: frozenset,
    paired: bool = False,
) -> str:
    """The row's WORLD — the tab membership, one precedence table.

    The backend side of the structural-first order the frontend's
    ``deriveDestination`` renders (the same rule, the same precedence —
    the reports read the stored bucket/pair link, the grid re-derives
    through the frontend module; this is the classification-time home):

    1. the ``loan`` bucket → **Loans** (debt servicing, whatever the
       category says);
    2. a ``transfer_pair_id`` → **Transfers** (the pair link wins over
       every other signal — the caller passes the pair state through
       ``paired``; at classification time the pair link is the STAMPED
       ``leg`` — a paired leg carries outflow/inflow);
    3. a bound MORTGAGE-kind account → **Mortgages**;
    4. a bound CREDIT-CARD account + a POSITIVE amount → the CARD FAMILY
       split: the transfer-family positives (the card-payment family)
       file under **Loans** (debt servicing — the card's world), the rest
       (the refund family: the ``Refund`` category / a non-transfer
       positive) under **Refunds** (§12.7zzz);
    5. the pre-pairing transfer gate: a transfer-category row with a
       POSITIVE amount and no pair link → **Transfers**;
    6. the legacy category names: ``Mortgage`` → **Mortgages**,
       ``Debt Payments`` → **Loans**, ``Refund`` → **Refunds**;
    7. ``amount > 0`` → **Incomes**, ``amount < 0`` → **Payments**.
    """
    if bucket == "loan":
        return "Loans"
    if paired:
        return "Transfers"
    kind = account.kind if account is not None else None
    if kind == "mortgage":
        return "Mortgages"
    if kind == "credit_card" and amount is not None and amount > 0:
        # §12.7zzz: the card world splits by FAMILY — the transfer-family
        # positives are the card-payment family (debt servicing → Loans);
        # the rest of the positive card rows are the refund family.
        return "Loans" if (category or "") in transfer_names else "Refunds"
    if (category or "") in transfer_names and amount is not None and amount > 0:
        return "Transfers"
    if category == "Mortgage":
        return "Mortgages"
    if category == "Debt Payments":
        return "Loans"
    if category == "Refund":
        return "Refunds"
    if amount is not None and amount > 0:
        return "Incomes"
    return "Payments"


#: The flag vocabulary — the staged table's fix prompts (the value IS the
#: human wording; the flag's PRESENCE is the signal).
FLAG_ACCOUNT = "account"
FLAG_CATEGORY = "category"
FLAG_BUCKET = "bucket"
FLAG_LEG = "leg"
FLAG_SOURCE = "source"

FLAG_TEXTS: Dict[str, str] = {
    FLAG_ACCOUNT: "Unbound — pick or create an account",
    FLAG_CATEGORY: "No category — pick one",
    FLAG_BUCKET: "Untagged — bind an account first",
    FLAG_LEG: "Unpaired — the counterpart leg is missing",
    FLAG_SOURCE: "Unassigned",
}


def staged_flags(
    row: FlaggedRow,
    *,
    transfer_names: frozenset,
    paired: bool = False,
) -> Dict[str, str]:
    """The per-cell flag map for one classified row.

    Each flag answers "what is missing, and what fixes it" — derived FROM
    the same values that fill the cells, so a flag can never contradict a
    value:

    - ``account`` — the row carries no binding;
    - ``category`` — no category resolved (the chain returned nothing);
    - ``bucket`` — nothing identified a bucket (the row is unbound AND
      its category carries no bucket);
    - ``leg`` — a transfer-category row the pairing never paired
      (``paired`` False);
    - ``source`` — the row sources nothing (informational — the Unassigned
      state the reports show).

    ``transfer_names`` is the ``is_transfer`` category-name set (the
    caller loads it once per batch — the same set the bucket + pairing
    stages use; the flag gate never re-queries).
    """
    flags: Dict[str, str] = {}
    if row.account_id is None:
        flags[FLAG_ACCOUNT] = FLAG_TEXTS[FLAG_ACCOUNT]
    if row.category is None:
        flags[FLAG_CATEGORY] = FLAG_TEXTS[FLAG_CATEGORY]
    if row.bucket is None:
        flags[FLAG_BUCKET] = FLAG_TEXTS[FLAG_BUCKET]
    transfer = (row.category or "").strip() in transfer_names
    if transfer and not paired and row.leg_partner_line is None:
        flags[FLAG_LEG] = FLAG_TEXTS[FLAG_LEG]
    if row.source_id is None:
        flags[FLAG_SOURCE] = FLAG_TEXTS[FLAG_SOURCE]
    return flags
