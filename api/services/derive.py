"""The deterministic derive stage — bucket tags + transfer-leg pairing (§12.7zs).

ONE pure module holding every derivation the import pipelines share, so the
CSV pipeline (:mod:`api.services.process_csv`) and the document pipeline
(:mod:`api.services.process_doc`) run the SAME bucket tag and the SAME
transfer-leg algorithm instead of carrying three hand-synced copies:

- :func:`bucket_for` — the import-time bucket tag (§12.7zq): a bound
  account's kind + the row's sign decide the bucket (``SIGN_BUCKET`` —
  direction-truthful), an unbound row falls back to the category's own
  bucket, ``None`` when nothing identifies a bucket.
- :func:`plan_pairs` — the ``(date, abs(amount))`` transfer-leg pairing
  (S2): a negative leg consumes one positive leg of the same key.
- :func:`stamp_pairs` — the §12.7zr leg algorithm: a USER-seeded leg
  keeps its direction, the unseeded partner receives the pair's
  complement; a surplus (unpaired) transfer leg takes the neutral
  ``"transfer"`` stamp. The pair math still runs — the Transfer row still
  forms from the pair regardless of which side the user chose.
- :func:`link_pairs` — the post-flush Transfer-row creation + the pair-id
  and direction stamps on the leg rows (the body of the old
  ``_link_transfer_pairs``).

Pure and deterministic — no session, no DB writes. The callers pass the
already-resolved inputs (the account row, the amount, the category-bucket
map). ``sign_bucket`` is imported lazily inside :func:`bucket_for`:
``api.seed`` imports :mod:`api.services.process_csv` (``category_alias_key``),
so a top-level import here would cycle.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Dict, List, Optional, Protocol, Sequence, Tuple

from api.database import money, parse_decimal
from api.models import Account, IncomeSource, Transfer, Transaction

ZERO = Decimal("0")

#: The transfer-leg directions a row can carry (§12.7zr).
LEG_OUTFLOW = "outflow"
LEG_INFLOW = "inflow"
LEG_TRANSFER = "transfer"
LEG_VALUES = frozenset({LEG_OUTFLOW, LEG_INFLOW, LEG_TRANSFER})


class LegRow(Protocol):
    """The minimal row shape :func:`stamp_pairs` needs.

    Both ``_PlannedRow`` (the commit/plan pipeline) and ``ProcessedRow``
    (the process endpoint's response row) satisfy this — the stamp
    algorithm is written ONCE here and runs on either.
    """

    #: ``"outflow"`` / ``"inflow"`` / ``"transfer"``, or None when the row
    #: carries no leg yet.
    leg: Optional[str]
    #: Whether ``leg`` came from the row's OWN explicit override (the user's
    #: Edit-Selected choice) rather than the pairing's stamp.
    leg_seeded: bool
    #: The category name — checked against ``transfer_names`` to decide
    #: whether the row participates in pairing at all.
    category: Optional[str]


@dataclass
class PairPlan:
    """One completed transfer pair: the two legs' indexes into the rows.

    ``outflow_index`` is the money-LEAVES leg (the negative one, or the
    user's seeded outflow) and ``inflow_index`` the money-arrives leg —
    the pair's structural truth, independent of which side the user's
    override picked.
    """

    outflow_index: int
    inflow_index: int


def bucket_for(
    account: Optional[Account],
    amount: Decimal,
    category_bucket: Optional[str],
) -> Optional[str]:
    """The import-time bucket tag for one row (§12.7zq).

    Deterministic and fail-safe:

    1. A bound account: its kind's world + the row's sign decide the
       bucket through :func:`api.seed.sign_bucket` (``SIGN_BUCKET`` —
       deposit = money coming in, payment = money going out, loan = the
       mortgage world; the tag is direction-truthful, the account binding
       is the world identification).
    2. Unbound: the category's own bucket.
    3. ``None`` when nothing identifies a bucket (the tag stays null).

    Pure — no session: the two inputs the derivation needs (the resolved
    account row + the committed amount) arrive already resolved by the
    caller. ``sign_bucket`` is imported lazily — ``api.seed`` imports the
    CSV pipeline module (``category_alias_key``), so a top-level import
    would cycle.
    """
    from api.seed import sign_bucket

    if account is not None:
        bucket = sign_bucket(account.kind, amount)
        if bucket is not None:
            return bucket
    return category_bucket


def complement(leg: str) -> Optional[str]:
    """The paired direction for the other leg when ``leg`` is the user's.

    ``"outflow"`` ↔ ``"inflow"``; ``"transfer"`` has no complement (an
    unpaired leg's partner is unpaired too), so it returns None and the
    caller stamps the derived value instead.
    """
    if leg == LEG_OUTFLOW:
        return LEG_INFLOW
    if leg == LEG_INFLOW:
        return LEG_OUTFLOW
    return None


def source_for(
    description: str,
    category: Optional[str],
    amount: Decimal,
    transfer_names: frozenset,
    sources: Sequence[IncomeSource],
) -> Optional[int]:
    """The income source an existing source row would claim (§12.7zu).

    Deterministic and fail-safe: a source is a SOURCE OF INCOME — the
    SIGN is the guard (only a POSITIVE row can claim one), so a
    transfer-category row whose description matches an existing source
    family still claims it (the bank preview's Source column shows the
    derived source for an "ACH"-labelled payroll row — the category is
    a suggestion, not a verdict on where the money came from). The
    description runs through the §12.7zk family-label normalization (the
    SAME helper the suggestions panel uses — digit tokens, statement
    boilerplate and trailing role tokens strip), and the normalized
    label is matched against the existing sources' names
    case-insensitively. ``None`` when the row sources nothing (a
    payment, or no source matches) — the caller keeps the row
    ``Unassigned``.

    Pure — no session: the caller passes the already-loaded sources and
    the resolved amount. The match is the family label's TITLE-CASE
    against the source name's title-case (the suggestions panel's own
    matching rule), so a source created from a proposal always re-matches
    its own family's rows. ``transfer_names`` is accepted for call-site
    symmetry (the family-label match ignores it).
    """
    if amount <= ZERO:
        return None
    from api.services.incomes import _source_family_label

    label = _source_family_label(description)
    if not label:
        return None
    target = label.title()
    for source in sources:
        if source.name.strip().title() == target:
            return source.id
    return None


def plan_pairs(
    rows: Sequence[LegRow],
    amounts: Sequence[Decimal],
    transfer_names: frozenset,
    *,
    same_sign: bool = False,
) -> List[PairPlan]:
    """Pair same-date, equal-amount transfer legs (S2).

    Rows are grouped by ``(date, abs(amount))`` among transfer-category
    rows only. By default a NEGATIVE leg consumes one POSITIVE leg of the
    same key (first match by row order) — the sign-driven pairing. With
    ``same_sign=True`` (the bank statement's cross-group pass: the
    statement rows carry no reliable sign across accounts) the pairing is
    order-driven instead — the first row becomes the outflow leg.

    Unpaired transfer rows appear in no pair; :func:`stamp_pairs` stamps
    them the neutral ``"transfer"`` direction.
    """
    positives: Dict[Tuple[date, Decimal], List[int]] = defaultdict(list)
    negatives: Dict[Tuple[date, Decimal], List[int]] = defaultdict(list)
    singles: Dict[Tuple[date, Decimal], List[int]] = defaultdict(list)
    for index, (row, amount) in enumerate(zip(rows, amounts)):
        if row.category not in transfer_names:
            continue
        key = (row.date, abs(amount))  # type: ignore[attr-defined]
        if same_sign:
            singles[key].append(index)
            continue
        if amount > ZERO:
            positives[key].append(index)
        elif amount < ZERO:
            negatives[key].append(index)
    pairs: List[PairPlan] = []
    if same_sign:
        for key in sorted(singles):
            members = singles[key]
            if len(members) == 2:
                pairs.append(PairPlan(outflow_index=members[0], inflow_index=members[1]))
        return pairs
    for key in sorted(negatives):
        negative_indexes = negatives[key]
        positive_indexes = positives.get(key, [])
        for order, negative_index in enumerate(negative_indexes):
            if order < len(positive_indexes):
                pairs.append(
                    PairPlan(outflow_index=negative_index, inflow_index=positive_indexes[order])
                )
    return pairs


def stamp_pairs(
    rows: List[LegRow],
    pairs: Sequence[PairPlan],
    transfer_names: frozenset,
) -> Dict[int, int]:
    """Stamp the pair legs (both directions + each leg's partner) onto rows.

    The §12.7zr algorithm, written ONCE:

    - a row whose leg came from the USER's explicit override
      (``leg_seeded``) KEEPS its direction;
    - the UNSEEDED partner receives the pair's complement
      (:func:`complement`) — the user's choice decides which side is
      outflow vs inflow, while the pair still forms;
    - both legs unseeded → the derived stamp (the negative leg first =
      outflow, per :func:`plan_pairs`);
    - a surplus (unpaired) transfer leg takes the neutral
      ``"transfer"`` stamp.

    Returns ``{row_index: partner_row_index}`` for every paired row (both
    directions) so the caller can record the partner line on the row.
    """
    partner_by_index: Dict[int, int] = {}
    for pair in pairs:
        out_row = rows[pair.outflow_index]
        in_row = rows[pair.inflow_index]
        out_complement = complement(in_row.leg) if in_row.leg_seeded else None
        in_complement = complement(out_row.leg) if out_row.leg_seeded else None
        if not out_row.leg_seeded:
            out_row.leg = out_complement if out_complement is not None else LEG_OUTFLOW
        if not in_row.leg_seeded:
            in_row.leg = in_complement if in_complement is not None else LEG_INFLOW
        partner_by_index[pair.outflow_index] = pair.inflow_index
        partner_by_index[pair.inflow_index] = pair.outflow_index
    # The surplus: an unpaired transfer leg with no leg yet takes the
    # neutral stamp. (A leg that already carries one — the user's or a
    # group-plan's — keeps it.)
    for index, row in enumerate(rows):
        if row.category not in transfer_names:
            continue
        if index not in partner_by_index and row.leg is None:
            row.leg = LEG_TRANSFER
    return partner_by_index


def link_pairs(
    db,
    created: Sequence[Transaction],
    pairs: Sequence[PairPlan],
    transfer_names: frozenset,
) -> List[int]:
    """Create one Transfer row per completed pair and stamp the legs (S2).

    Runs after the leg transactions are flushed (so their ids exist) and
    before the caller commits. ``pairs`` indexes ``created`` 1:1 (the
    commit builds both in the same order). A key with a surplus leg (odd
    count) leaves the surplus unpaired. Unpaired transfer legs are
    stamped ``direction="transfer"`` so the Banking-settings backfill can
    complete them later. Returns the created Transfer ids.
    """
    transfer_ids: List[int] = []
    paired_ids: set[int] = set()
    for pair in pairs:
        outflow_leg = created[pair.outflow_index]
        inflow_leg = created[pair.inflow_index]
        paired_ids.add(outflow_leg.id)
        paired_ids.add(inflow_leg.id)
        amount = parse_decimal(outflow_leg.amount, field="transactions.amount")
        transfer = Transfer(
            from_account_id=outflow_leg.account_id,
            to_account_id=inflow_leg.account_id,
            amount=abs(money(amount, field="transactions.amount")),
            transfer_date=outflow_leg.date,
            note=outflow_leg.description,
        )
        db.add(transfer)
        db.flush()
        outflow_leg.transfer_pair_id = transfer.id
        inflow_leg.transfer_pair_id = transfer.id
        transfer_ids.append(transfer.id)
    # Unpaired transfer legs get the neutral ``transfer`` direction.
    for transaction in created:
        if (
            transaction.category in transfer_names
            and transaction.direction is None
            and transaction.id not in paired_ids
        ):
            transaction.direction = LEG_TRANSFER
    return transfer_ids
