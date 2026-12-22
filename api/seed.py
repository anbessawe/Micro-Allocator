"""Seed defaults for ledger state and financial tracker categories."""

from __future__ import annotations

from sqlalchemy.orm import Session

from api.models import FinancialCategory, KVState, MerchantRule
from api.services.imports import category_alias_key

#: KVState key holding the bank-category alias map (shared with the
#: imports service so the seed and the resolution table agree).
ALIASES_KEY = "bank_category_aliases"


DEFAULT_STATE = {
    "virtual_cap": "0.00",
    "paused": "false",
    "regime": "BULL",
    "tax_sgov_basis": "0.00",
    "trading_mode": "paper",
}

# Child support is modeled as an outgoing payment, grouped with other
# household outflows such as mortgage.
DEFAULT_CATEGORIES = [
    ("Salary", "Primary employment income", True),
    ("Retirement", "Retirement account contributions", True),
    ("Bonus", "Annual or performance bonuses", True),
    ("Freelance / Contract", "Contract and gig work income", True),
    ("Rental Income", "Rent collected from properties", True),
    ("Dividends & Interest", "Portfolio dividends and interest", True),
    ("Side Business", "Small business or side hustle income", True),
    ("Gifts & Inheritance", "Gifts received and inheritance", True),
    ("Other Income", "Other sources of income", True),
    ("Housing", "Rent and utilities", False),
    ("Mortgage", "Mortgage payments", False),
    ("Child Support", "Child support payments made", False),
    ("Food & Dining", "Groceries, restaurants", False),
    ("Transportation", "Gas, public transit, car payments", False),
    ("Insurance", "Life, health, property insurance", False),
    ("Entertainment", "Movies, hobbies, subscriptions", False),
    ("Utilities", "Electricity, gas, water bills", False),
    ("Personal Care", "Haircuts, cosmetics, etc.", False),
    ("Healthcare", "Doctor visits, prescriptions", False),
    ("Debt Payments", "Credit cards, loans", False),
    ("Taxes", "Federal, state, local taxes", False),
    ("Other Expenses", "Other expenses not categorized", False),
    # Permanently seeded catch-all: the delete-with-replacement flow moves
    # rows here when no explicit replacement is chosen (idempotent).
    ("Uncategorized", "Rows that haven't been categorized yet", False),
]

#: S2 (D2/D10) third sign class: inter-account money movement — card
#: payments, mortgage payments from checking, internal transfers. Seeded
#: as a transfer category (sign-agnostic; excluded from the income/
#: payment reports). Kept separate from ``DEFAULT_CATEGORIES`` so the
#: 3-tuple shape stays untouched.
TRANSFER_CATEGORY = (
    "Transfers",
    "Money moved between your own accounts (card payments, internal transfers)",
)

#: §12.7c: the sign-mismatch sink — a sign-agnostic INCOME-side category
#: (refunds, credits, reversals). A refund is money coming back INTO the
#: card, so it counts as income even when the export signs it negative.
#: Bank labels whose app category carries the opposite sign of the row
#: (e.g. "Airfare" expenses) resolve here instead of proposing a duplicate
#: category with the other sign. Unlike ``is_transfer``, Refund rows still
#: count in the reports (income bucket).
REFUND_CATEGORY = (
    "Refund",
    "Refunds, credits and reversals (money back into the card)",
)

#: Seeded bank-category alias: the card issuer's ``Payment/Credit`` label
#: resolves to the transfer category (alias-keyed ``payment-credit``).
#: Idempotent — the seed overwrites it when the target changes.
TRANSFER_ALIASES = (
    ("Payment/Credit", "Transfers"),
)

#: Seeded merchant rules (D10 transfer family). The descriptions live in
#: the bank statements the user imports, so the rules make the transfer
#: category deterministic for the built-in patterns' near-misses (NFCU
#: spells the card payment "Mobile Pmt"; the built-in list has only
#: "mobile pymt"). Idempotent insert; a user-edited rule keeps its row.
DEFAULT_MERCHANT_RULES = (
    ("mobile pmt", "Transfers"),
    ("paid to", "Transfers"),
    ("withdrwl", "Transfers"),
    ("atm", "Transfers"),
)


def seed_defaults(db: Session) -> None:
    """Insert missing defaults and migrate the child-support classification."""
    existing_keys = {row.key for row in db.query(KVState.key).all()}
    for key, value in DEFAULT_STATE.items():
        if key not in existing_keys:
            db.add(KVState(key=key, value=value))

    categories_by_name = {
        row.name: row for row in db.query(FinancialCategory).all()
    }
    for name, description, is_income in DEFAULT_CATEGORIES:
        existing = categories_by_name.get(name)
        if existing is None:
            db.add(
                FinancialCategory(
                    name=name, description=description, is_income=is_income
                )
            )
        else:
            # Keep names/descriptions current; child support is now a payment.
            existing.description = description
            existing.is_income = is_income

    # S2: the Transfers category is a third sign class — never an income
    # one. Idempotent insert + keep the description current.
    transfer_name, transfer_description = TRANSFER_CATEGORY
    transfer = categories_by_name.get(transfer_name)
    if transfer is None:
        db.add(
            FinancialCategory(
                name=transfer_name,
                description=transfer_description,
                is_income=False,
                is_transfer=True,
            )
        )
    else:
        transfer.description = transfer_description
        transfer.is_transfer = True
    # §12.7c: the Refund sink is sign-agnostic but income-side — a refund
    # is money coming back INTO the card, so it counts as income even when
    # the export signs it negative (unlike transfers it stays in the
    # reports). Idempotent insert + keep the description/flags current.
    refund_name, refund_description = REFUND_CATEGORY
    refund = categories_by_name.get(refund_name)
    if refund is None:
        db.add(
            FinancialCategory(
                name=refund_name,
                description=refund_description,
                is_income=True,
                sign_agnostic=True,
            )
        )
    else:
        refund.description = refund_description
        refund.is_income = True
        refund.sign_agnostic = True
    # Flush so the alias seed below can resolve the freshly inserted
    # transfer category by name (a fresh DB has none until this runs).
    db.flush()

    # S2: seed the transfer aliases (e.g. Payment/Credit → Transfers) so
    # the card issuer's payment labels resolve deterministically. The
    # blob is rewritten every seed (last-writer-wins, deterministic).
    import json

    alias_row = db.get(KVState, ALIASES_KEY)
    raw_map = {}
    if alias_row is not None:
        try:
            raw_map = json.loads(alias_row.value)
        except Exception:
            raw_map = {}
    for bank_label, target in TRANSFER_ALIASES:
        key = category_alias_key(bank_label)
        if db.query(FinancialCategory.id).filter_by(name=target).first() is not None:
            raw_map[key] = {"bank_category": bank_label, "category": target}
    serialized = json.dumps(raw_map, sort_keys=True)
    if alias_row is None:
        db.add(KVState(key=ALIASES_KEY, value=serialized))
    else:
        alias_row.value = serialized

    # D10: seed the transfer-family merchant rules (mobile pmt / paid to /
    # withdrwl / atm → Transfers). Idempotent: a rule the user already
    # created (or edited) keeps its row; only missing patterns insert.
    existing_rules = {
        row.pattern: row
        for row in db.query(MerchantRule).all()
    }
    for pattern, category in DEFAULT_MERCHANT_RULES:
        if pattern in existing_rules:
            continue
        if db.query(FinancialCategory.id).filter_by(name=category).first() is None:
            continue
        db.add(MerchantRule(pattern=pattern, category=category, priority=0))
