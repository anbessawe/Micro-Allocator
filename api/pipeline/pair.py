"""Step 7 — the pairing stage (§12.7zzz spine): the shared algorithm +
the cross-commit driver.

Two homes in ONE file:

- :func:`plan_pairs` / :func:`stamp_pairs` / :func:`link_pairs` /
  :func:`cross_account_pair_plan` — the ALGORITHM (the §12.7zr stamp
  contract + the §12.7zxh cross-account preference), re-exported from
  :mod:`api.services.derive` unchanged — one algorithm, one entry point
  (the facade half of the stage map: "which algorithm does step 7 run?"
  answers here without grepping two service modules).
- :func:`pair_legs` + :func:`_repair_key_cross_account` — the cross-
  commit DRIVER (§12.7zzz slice 4, moved here from
  ``process_csv.pair_legs``): the leg transactions are already flushed
  and may come from SEPARATE commits (e.g. one NFCU combined statement
  splits its checking/savings legs into one batch per account), so the
  pairing pass owns them — the same stage as the algorithm.

The driver's conventions (the contract the commit path + the statement
bridges share):
legs group by ``(date, abs(amount))``; the outflow/from leg is the
NEGATIVE one (money leaves), matching ``commit_import``'s sign
convention; same-sign groups keep the historical id-order determinism;
a surplus leg leaves the surplus unpaired; ``cross_account=True`` runs
the statement-level REPAIR — every leg of a key is a candidate, the
cross-account money move wins the key, the displaced same-account leg
unlinks with the neutral ``transfer`` stamp, and the Transfer row is
REPOINTED (reused, never orphaned).
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Dict, List, Optional, Sequence, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from api.database import money, parse_decimal
from api.models import Transfer, Transaction
from api.services import derive
from api.services.derive import (
    PairPlan,
    cross_account_pair_plan,
    link_pairs,
    plan_pairs,
    stamp_pairs,
)

ZERO = Decimal("0.00")

__all__ = [
    "PairPlan",
    "cross_account_pair_plan",
    "link_pairs",
    "pair_legs",
    "plan_pairs",
    "stamp_cross_account",
    "stamp_pairs",
]


def stamp_cross_account(
    rows: List[derive.LegRow],
    members: Sequence[object],
    transfer_names: frozenset,
    *,
    amount_of: object,
    identity_of: object,
    line_of: object,
) -> int:
    """One statement-level cross-account re-pair over a shared key group (§12.7zxh).

    The plan→stamp core BOTH statement passes run — the preview bridge's
    re-pair (``process_doc._fields_payload``) and the dry-run process
    stage (``process_bank``) — written ONCE (§12.7zzz slice 4) so the
    two can never drift:

    1. :func:`cross_account_pair_plan` plans the pairs over the members
       ``(amount, account identity, side hint)`` — the user's stamped
       ``outflow``/``inflow`` hint wins, else the sign decides;
    2. every member re-derives its leg from THIS pass — the group plan's
       stamps lose (each row's ``leg_partner_line`` clears; an unseeded
       ``leg`` takes the neutral ``transfer`` stamp); a USER-SEEDED leg
       keeps its own value (``leg_seeded`` — ``stamp_pairs`` protects it);
    3. :func:`stamp_pairs` stamps the pairs (the unseeded partner
       receives the pair's complement — the explicit choice decides which
       side is outflow vs inflow; the pair still forms);
    4. each paired row's ``leg_partner_line`` records its partner's
       ``line_of(member)`` (the caller's own line vocabulary — the
       statement-level line or the status row's index).

    ``rows`` aligns 1:1 with ``members`` (the :class:`derive.LegRow`
    view of each member — ``category``/``leg``/``leg_seeded``/
    ``leg_partner_line``). Returns the number of pairs formed.
    """
    plans = cross_account_pair_plan(
        [
            (
                amount_of(member),
                identity_of(member),
                row.leg if row.leg in (derive.LEG_OUTFLOW, derive.LEG_INFLOW) else None,
            )
            for member, row in zip(members, rows)
        ]
    )
    # Every member of a multi-member key re-derives its leg from THIS
    # pass — the group plan's stamps lose. Reset first (the displaced
    # legs keep the neutral stamp below); a USER-SEEDED leg keeps its
    # own value (``leg_seeded`` — ``stamp_pairs`` protects it).
    for row in rows:
        row.leg_partner_line = None
        if not row.leg_seeded:
            row.leg = derive.LEG_TRANSFER
    pair_plans = [
        PairPlan(outflow_index=out_index, inflow_index=in_index)
        for out_index, in_index in plans
    ]
    partner_by_index = stamp_pairs(rows, pair_plans, transfer_names)
    for index in range(len(members)):
        partner = partner_by_index.get(index)
        if partner is not None:
            rows[index].leg_partner_line = line_of(members[partner])
    return len(pair_plans)


def pair_legs(
    db: Session,
    legs: Sequence[Transaction],
    *,
    cross_account: bool = False,
) -> List[int]:
    """Pair transfer legs into Transfer rows, whichever commit made them.

    Cross-group variant of :func:`derive.link_pairs`'s body (S2): the
    leg transactions are already flushed and may come from SEPARATE
    commits (e.g. one NFCU combined statement splits its checking/savings
    legs into one batch per account). Legs are grouped by
    ``(date, abs(amount))``: a group with exactly two legs becomes one
    Transfer. The outflow/from leg is the NEGATIVE one (money leaves),
    matching :func:`commit_import`'s sign convention; when both legs
    share a sign the deterministic id-order fallback picks the first
    (the golden fixture pins that path for same-sign statement legs).
    A group with a surplus leg leaves the surplus unpaired. Legs already
    carrying a ``transfer_pair_id`` are skipped (only fresh, unpaired
    legs are considered). Returns the created Transfer ids.

    ``cross_account=True`` (§12.7zxh) runs the statement-level REPAIR
    instead: every leg of a key is a candidate (paired legs included —
    the per-group commits paired greedily WITHIN each account), the
    cross-account money move wins the key via
    :func:`derive.cross_account_pair_plan`, the displaced same-account
    leg unlinks with the neutral ``transfer`` stamp, and the Transfer
    row is REPOINTED (reused, never orphaned). Legs whose pair partner
    sits outside the input group (an earlier commit) are frozen.
    """
    keys: Dict[Tuple[date, Decimal], List[Transaction]] = defaultdict(list)
    if cross_account:
        for transaction in legs:
            amount = parse_decimal(transaction.amount, field="transactions.amount")
            keys[(transaction.date.date(), abs(amount))].append(transaction)
        transfer_ids: List[int] = []
        for (_day, _amount), group in keys.items():
            transfer_ids.extend(_repair_key_cross_account(db, group))
        return transfer_ids
    for transaction in legs:
        if transaction.transfer_pair_id is not None:
            continue
        amount = parse_decimal(transaction.amount, field="transactions.amount")
        keys[(transaction.date.date(), abs(amount))].append(transaction)
    transfer_ids = []
    for (_day, _amount), group in keys.items():
        if len(group) != 2:
            continue

        def _pair_sort_key(row: Transaction) -> Tuple[int, int, str]:
            row_amount = parse_decimal(row.amount, field="transactions.amount")
            # Negative leg first = money leaves = outflow/from; equal-sign
            # groups keep the historical id-order determinism.
            return (0 if row_amount < ZERO else 1, row.id, row.description or "")

        group.sort(key=_pair_sort_key)
        outflow_leg, inflow_leg = group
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
        outflow_leg.direction = derive.LEG_OUTFLOW
        inflow_leg.direction = derive.LEG_INFLOW
        transfer_ids.append(transfer.id)
    return transfer_ids


def _repair_key_cross_account(
    db: Session, group: Sequence[Transaction]
) -> List[int]:
    """§12.7zxh: re-pair one ``(date, abs(amount))`` key's legs, cross-account first.

    The statement's per-group commits pair greedily WITHIN each account;
    this pass repairs the result — the cross-account money move (the
    savings outflow ↔ the checking inflow) wins the key, the displaced
    same-account leg unlinks with the neutral ``transfer`` stamp, and
    the Transfer row is REPOINTED (the outflow leg's existing Transfer
    survives with the new pair; a Transfer whose every leg left is
    deleted, so no orphan rows remain). Legs whose pair partner sits
    outside the group (an earlier commit) are frozen — this pass never
    steals across commits.
    """
    if len(group) < 2:
        return []
    member_ids = {transaction.id for transaction in group}
    # Freeze legs whose partner sits outside this group: their pair
    # belongs to an earlier commit and this pass must not disturb it.
    members: List[Transaction] = []
    for transaction in group:
        if transaction.transfer_pair_id is not None:
            partners = db.scalars(
                select(Transaction).where(
                    Transaction.transfer_pair_id == transaction.transfer_pair_id
                )
            ).all()
            if any(
                partner.id != transaction.id and partner.id not in member_ids
                for partner in partners
            ):
                continue
        members.append(transaction)
    if len(members) < 2:
        return []
    plans = derive.cross_account_pair_plan(
        [
            (
                parse_decimal(member.amount, field="transactions.amount"),
                member.account_id,
                member.direction
                if member.direction in (derive.LEG_OUTFLOW, derive.LEG_INFLOW)
                else None,
            )
            for member in members
        ]
    )
    # Remember each member's current Transfer (for the repoint), then
    # detach every candidate — the plans re-stamp from scratch.
    old_transfer_ids: Dict[int, Optional[int]] = {
        index: member.transfer_pair_id for index, member in enumerate(members)
    }
    for member in members:
        member.transfer_pair_id = None
    transfer_ids: List[int] = []
    paired_indexes: set = set()
    for out_index, in_index in plans:
        out_leg = members[out_index]
        in_leg = members[in_index]
        amount = parse_decimal(out_leg.amount, field="transactions.amount")
        transfer: Optional[Transfer] = None
        if old_transfer_ids[out_index] is not None:
            # The outflow leg's existing Transfer is REPOINTED to the new
            # pair — its displaced partner unlinks below; no orphan row.
            transfer = db.get(Transfer, old_transfer_ids[out_index])
        if transfer is None:
            transfer = Transfer(
                from_account_id=out_leg.account_id,
                to_account_id=in_leg.account_id,
                amount=abs(money(amount, field="transactions.amount")),
                transfer_date=out_leg.date,
                note=out_leg.description,
            )
            db.add(transfer)
            db.flush()
        else:
            transfer.from_account_id = out_leg.account_id
            transfer.to_account_id = in_leg.account_id
            transfer.amount = abs(money(amount, field="transactions.amount"))
            transfer.transfer_date = out_leg.date
            transfer.note = out_leg.description
        out_leg.transfer_pair_id = transfer.id
        in_leg.transfer_pair_id = transfer.id
        out_leg.direction = derive.LEG_OUTFLOW
        in_leg.direction = derive.LEG_INFLOW
        transfer_ids.append(transfer.id)
        paired_indexes.add(out_index)
        paired_indexes.add(in_index)
    # The displaced legs: unpaired, neutral stamp.
    for index, member in enumerate(members):
        if index not in paired_indexes:
            member.transfer_pair_id = None
            member.direction = derive.LEG_TRANSFER
    # Old Transfers whose every leg left are deleted (no orphan rows).
    for transfer_id in {
        tid for tid in old_transfer_ids.values() if tid is not None
    }:
        remaining = db.scalars(
            select(Transaction).where(Transaction.transfer_pair_id == transfer_id)
        ).all()
        if not remaining:
            stale = db.get(Transfer, transfer_id)
            if stale is not None:
                db.delete(stale)
    return transfer_ids
