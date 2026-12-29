"""The one-shot data backfills (§12.7zzz5) — the legacy-row migrations
that USED to ride ``seed_defaults`` move here.

Four blocks, each idempotent (a row already carrying the target value is
never rewritten — a user's later edit always survives):

1. :func:`bind_refund_source` (§12.7zxm) — the seeded "Refund" income
   source + every UNBOUND Refund-category transaction bound to it (the
   refund rows predate the source; the derivation only runs at commit, so
   the backfill is the only way they get a source without a re-import).
2. :func:`backfill_transaction_buckets` (§12.7zo/zq) — the NULL-bucket
   legacy rows tagged from their bound account's kind + the row's SIGN
   (re-run through the CLASSIFY stage — ``pipeline_classify.bucket_for``
   — so the derivation and the import paths share ONE entry point);
   unbound rows fall back to their category's bucket. Manual entries stay
   null (nothing identified a bucket at insert).
3. :func:`rebind_unpaired_transfers` (§12.7zxo → §12.7zzy) — a still-
   unpaired transfer row whose stamped institution names an institution
   with EXACTLY ONE account re-binds to it + its bucket re-tags against
   the NEW binding (the card-payment family's +$2,000 inflows belong to
   the card's world); an ambiguous/missing institution stays unbound —
   the Banking-settings card is the escape hatch, never a guess.
4. :func:`repoint_legacy_rules` (§12.7zd/zi/zxi) — the legacy merchant
   rules still carrying the OLD seeded target move to the NEW one, and
   the ``gpc`` row's priority converges on the seeded priority when the
   row still matches the old seeded shape.

Why this module exists: ``seed_defaults`` mixed PURE VOCABULARY (the
idempotent inserts — categories, aliases, rules) with ONE-SHOT DATA
MIGRATIONS (the four blocks above, which only fire on legacy rows). The
split keeps ``seed_defaults`` idempotent-by-construction and gives the
backfills their own traceable home; ``api.database.init_db`` runs
:func:`run_backfills` right after ``seed_defaults``.

The cycle rule holds: this module imports the pipeline's classify stage
(``api.pipeline.classify``) at module level — the spine imports nothing
from ``api.seed``/``api.backfills`` — and ``api.vocabulary`` (pure).
"""

from __future__ import annotations

from typing import Dict, List, Tuple

from sqlalchemy.orm import Session

from api.models import (
    Account,
    FinancialCategory,
    FinancialInstitution,
    IncomeSource,
    MerchantRule,
    Transaction,
)
from api.pipeline import classify as pipeline_classify

#: §12.7zxm: the seeded "Refund" income source — the user's 2026-12-26
#: ask ("transactions that are deposits and category refund" get the
#: income source Refund). No family-label match claims a refund row (the
#: descriptions are merchant strings like "PURCHASE ADJUSTMENT"), so the
#: source is seeded here and :func:`bind_refund_source` binds every
#: UNBOUND Refund-category row to it. The kind is ``refund`` (a
#: first-class kind in the sources taxonomy).
REFUND_SOURCE_NAME = "Refund"
REFUND_SOURCE_NOTES = "Refunds, credits and reversals (seeded)"

#: §12.7zd/zi: the legacy rule re-point — a rule whose row still carries
#: the OLD seeded target moves to the NEW one (the user keeps a manual
#: edit only when the row's category differs from BOTH targets).
#: "mobil" was retired from the seed (a substring of "MOBILE PYMT"/
#: "MOBILE RECURRING FROM CHK"/"MARTA- BREEZE MOBILE"), but a DB seeded
#: before the retirement still carries the row and it hijacks the
#: recurring-payment rows — re-pointed to Shopping.
LEGACY_RULE_REPOINT: Dict[str, Tuple[str, str]] = {
    "withdrwl": ("Transfers", "Withdrawals"),
    "atm": ("Transfers", "Withdrawals"),
    "mobil": ("Transportation", "Shopping"),
}

#: §12.7zxi: the seeded priority the ``gpc`` rule converges on.
GPC_PRIORITY = 1

#: §12.7zxi: the idempotent priority re-point — a production DB seeded
#: before the priority was introduced still carries the ``gpc`` row at
#: priority 0; bump it to the seeded priority ONLY while the row matches
#: the old seeded shape (the seeded category at priority 0). The seeded
#: priority IS ``GPC_PRIORITY``, so the table only names the pattern.
LEGACY_RULE_REPOINT_PRIORITY: Dict[str, int] = {"gpc": GPC_PRIORITY}


def bind_refund_source(db: Session) -> None:
    """Seed the Refund income source + bind the legacy refund rows (§12.7zxm).

    Idempotent: a name the user already created (in any case) keeps its
    row (the case-insensitive check mirrors the service's unique-name
    rule); a bound transaction keeps the user's binding.
    """
    refund_source = None
    for source in db.query(IncomeSource).all():
        if source.name.strip().casefold() == REFUND_SOURCE_NAME.casefold():
            refund_source = source
            break
    if refund_source is None:
        refund_source = IncomeSource(
            name=REFUND_SOURCE_NAME, kind="refund", notes=REFUND_SOURCE_NOTES
        )
        db.add(refund_source)
        db.flush()
    refund_txs: List[Transaction] = [
        tx
        for tx in db.query(Transaction).all()
        if tx.category.strip().casefold() == "refund" and tx.source_id is None
    ]
    for tx in refund_txs:
        tx.source_id = refund_source.id


def backfill_transaction_buckets(db: Session) -> None:
    """Tag the legacy rows' NULL bucket (§12.7zo + §12.7zq).

    The column was added AFTER the first prod import, so every
    pre-existing transaction still carries NULL. The backfill re-runs the
    CLASSIFY stage (step 6 — ``pipeline_classify.bucket_for``) over the
    legacy rows: the bound account's kind + the row's sign (via
    ``SIGN_BUCKET``) decide the tag, unbound rows fall back to their
    category's bucket, nothing-identified stays null. Idempotent: a
    tagged row is never rewritten, so a user's later re-tag survives.
    """
    accounts_by_id: Dict[int, Account] = {
        row.id: row for row in db.query(Account).all()
    }
    category_buckets: Dict[str, str] = {
        row.name: row.bucket for row in db.query(FinancialCategory).all()
    }
    for tx in db.query(Transaction).all():
        if tx.bucket is not None:
            continue
        account = accounts_by_id.get(tx.account_id) if tx.account_id else None
        category_bucket = category_buckets.get(tx.category)
        # MoneyColumn already parses to Decimal on load; the backfill
        # only needs the sign. The classify stage never returns a value
        # for a None amount (a tagged-amount row always resolves).
        tx.bucket = pipeline_classify.bucket_for(
            account, tx.amount, category_bucket
        )


def rebind_unpaired_transfers(db: Session) -> None:
    """Restore the still-unpaired transfer rows' bindings (§12.7zzy).

    §12.7zxo had cleared every still-unpaired transfer row's binding;
    the 2026-12-27 user ask reversed it ("I was expecting to always have
    an account no matter what"). This backfill re-binds a row whose
    stamped institution names an institution with EXACTLY ONE account;
    an ambiguous/missing institution stays unbound. The bucket re-tags
    against the NEW binding through the CLASSIFY stage (the
    unbind-era category tag described the unpaired state — the
    card-payment family's +$2,000 inflows belong to the card's world).
    Idempotent: a row already bound keeps its binding.
    """
    transfer_names = {
        row.name
        for row in db.query(FinancialCategory).all()
        if row.is_transfer
    }
    accounts = db.query(Account).all()
    for tx in db.query(Transaction).all():
        if (
            tx.category.strip() not in transfer_names
            or tx.transfer_pair_id is not None
            or tx.account_id is not None
        ):
            continue
        institution = (
            db.get(FinancialInstitution, tx.financial_institution_id)
            if tx.financial_institution_id is not None
            else None
        )
        if institution is None:
            continue
        candidates = [
            account
            for account in accounts
            if account.institution.strip().casefold()
            == institution.canonical_name.strip().casefold()
        ]
        if len(candidates) == 1:
            tx.account_id = candidates[0].id
            rebucketed = pipeline_classify.bucket_for(candidates[0], tx.amount, None)
            if rebucketed is not None:
                tx.bucket = rebucketed


def repoint_legacy_rules(db: Session) -> None:
    """Converge the legacy merchant rules onto the seeded shape (§12.7zd/zi/zxi).

    A rule whose row still carries the OLD seeded target moves to the NEW
    one (:data:`LEGACY_RULE_REPOINT`); the ``gpc`` row's priority
    converges on the seeded priority ONLY while the row still matches the
    old seeded shape (the seeded category at priority 0). A user-edited
    row (a different category OR a manually-set priority) is kept.
    """
    existing_rules: Dict[str, MerchantRule] = {
        row.pattern: row for row in db.query(MerchantRule).all()
    }
    for pattern, (old_target, new_target) in LEGACY_RULE_REPOINT.items():
        existing = existing_rules.get(pattern)
        if existing is not None and existing.category == old_target:
            existing.category = new_target
    # The priority re-point: the old seeded shape a legacy row must still
    # carry for the re-point to touch it — the seeded category at
    # priority 0. ``LEGACY_RULE_REPOINT`` already migrated its row's
    # category, so a pattern present there checks the NEW category.
    for pattern, priority in LEGACY_RULE_REPOINT_PRIORITY.items():
        existing = existing_rules.get(pattern)
        repoint = LEGACY_RULE_REPOINT.get(pattern)
        old_shape_category = repoint[1] if repoint is not None else "Utilities"
        if (
            existing is not None
            and existing.priority == 0
            and existing.category == old_shape_category
        ):
            existing.priority = priority


def run_backfills(db: Session) -> None:
    """The full backfill pass — the four blocks in order.

    Order matters: the refund bind + the bucket backfill run first (the
    re-bind block re-tags buckets against NEW bindings, so it must run
    AFTER the bucket backfill tags the legacy rows), then the rule
    re-point (independent). Idempotent as a whole — a second run is a
    no-op.
    """
    bind_refund_source(db)
    backfill_transaction_buckets(db)
    rebind_unpaired_transfers(db)
    repoint_legacy_rules(db)


__all__ = [
    "GPC_PRIORITY",
    "LEGACY_RULE_REPOINT",
    "LEGACY_RULE_REPOINT_PRIORITY",
    "REFUND_SOURCE_NAME",
    "REFUND_SOURCE_NOTES",
    "backfill_transaction_buckets",
    "bind_refund_source",
    "rebind_unpaired_transfers",
    "repoint_legacy_rules",
    "run_backfills",
]
