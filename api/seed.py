"""Seed defaults for ledger state and financial tracker categories."""

from __future__ import annotations

from decimal import Decimal
from typing import Dict, Optional

from sqlalchemy.orm import Session

from api.models import (
    Account,
    FinancialCategory,
    FinancialInstitution,
    IncomeSource,
    KVState,
    MerchantRule,
    Transaction,
)
from api.services.process_csv import category_alias_key

#: §12.7zzz slice 4: the seed backfills re-run the pipeline's CLASSIFY
#: stage (step 6) over the legacy rows — the bucket derivation the import
#: paths use has ONE entry point (``api/pipeline/classify``), so the
#: backfill and the commit can never drift. Lazy-friendly: the spine
#: imports nothing from ``api.seed`` at module level (the ``sign_bucket``
#: import inside ``derive.bucket_for`` stays lazy for the same reason).
from api.pipeline import classify as pipeline_classify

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
    # §12.7x: the two spend categories the user's real BofA import needed —
    # grocery-store rows and retail-clothing rows used to fall to the sign
    # fallback ("Other Expenses") because only Food & Dining existed.
    ("Groceries", "Supermarket and grocery store purchases", False),
    ("Clothing", "Clothing and apparel stores", False),
    # §12.7y: the five categories the user approved for the full statement
    # scan — the debit statements' fee rows and the Capital One template's
    # Amazon/Kindercare/Spotify/airfare families had no home.
    ("Kids", "Childcare, kids' activities and school", False),
    ("Shopping", "General retail purchases (Amazon, Best Buy, etc.)", False),
    ("Subscriptions", "Recurring digital subscriptions (Spotify, etc.)", False),
    ("Travel", "Airfare, hotels, rides and trips", False),
    ("Bank Fees", "Overdraft, maintenance and NSF fees", False),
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
    # §12.7zj: the six categories the prod vocabulary carried that the seed
    # did not — promoted so a fresh DB rebuilds the exact vocabulary (the
    # "keep vs. rebuild" agreement). All payment-side, all real statement
    # families (Capital One's Merchandise label, the gas-station rows, the
    # card's interest-charge family, the service/shipping rows, the phone
    # and internet bills). The manual Airfare/Lodging/Other Travel/
    # Professional Services categories were folded away instead: Travel
    # already covers the trip families.
    ("Merchandise", "General merchandise purchases", False),
    ("Gas/Automotive", "Gas stations and auto expenses", False),
    ("Fee/Interest Charge", "Card interest charges and late fees", False),
    ("Other Services", "Shipping, offices, memberships and other services", False),
    ("Phone/Cable", "Phone and cable bills", False),
    ("Internet", "Internet service bills", False),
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

#: §12.7zxm: the seeded "Refund" income source — the user's 2026-12-26
#: ask ("transactions that are deposits and category refund" get the
#: income source Refund). No family-label match claims a refund row (the
#: descriptions are merchant strings like "PURCHASE ADJUSTMENT"), so the
#: source is seeded here and the ``seed_defaults`` backfill binds every
#: UNBOUND Refund-category row to it (idempotent — a bound row keeps the
#: user's binding). The kind is ``refund`` (a first-class kind in the
#: sources taxonomy, same as ``_source_kind_for`` proposes).
REFUND_SOURCE_NAME = "Refund"
REFUND_SOURCE_NOTES = "Refunds, credits and reversals (seeded)"

#: Seeded bank-category alias: the card issuer's ``Payment/Credit`` label
#: resolves to the transfer category (alias-keyed ``payment-credit``).
#: Idempotent — the seed overwrites it when the target changes.
TRANSFER_ALIASES = (
    ("Payment/Credit", "Transfers"),
)

#: §12.7zd: the cash-withdrawal category — ATM/debit withdrawals are cash
#: leaving the account for real-world spending, not inter-account money
#: movement, so they file under their own payment category instead of
#: Transfers. Payment-side (negative amounts only).
WITHDRAWALS_CATEGORY = (
    "Withdrawals",
    "ATM and debit-card cash withdrawals",
)

#: §12.7zo: the main-category bucket assignment — the three buckets the
#: import pipeline tags transactions with (deposit / payment / loan),
#: keyed by category NAME. The buckets sit beside the sign classes
#: (``is_income``/``is_transfer``/``sign_agnostic`` keep the sign
#: validation); this table groups the vocabulary by relatedness so no
#: category appears in two buckets:
#:
#: - ``deposit`` — money coming in: the income categories plus the seeded
#:   ``Refund`` sink (a refund is money back INTO the card, income-side).
#: - ``loan`` — debt servicing: the seeded mortgage category and the
#:   debt-payments category (the two categories a loan account's rows
#:   file under).
#: - ``payment`` — everything else: the spend families, the catchalls,
#:   the sign-agnostic ``Transfers`` category (money moved between the
#:   user's own accounts is not a deposit) and the cash withdrawals.
#:
#: Idempotent: ``seed_defaults`` writes the value onto every category it
#: knows and leaves user-created categories at their derived default.
CATEGORY_BUCKETS = {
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
SIGN_BUCKET: Dict[str, Dict[str, str]] = {
    "checking": {"+": "deposit", "-": "payment"},
    "savings": {"+": "deposit", "-": "payment"},
    "credit_card": {"+": "deposit", "-": "payment"},
    "mortgage": {"+": "deposit", "-": "loan"},
    "investment": {"+": "deposit", "-": "payment"},
    "employer": {"+": "deposit", "-": "payment"},
    "other": {"+": "deposit", "-": "payment"},
}


def sign_bucket(kind: str, amount: Decimal) -> Optional[str]:
    """The direction-truthful bucket tag for one row (§12.7zq).

    Pure and deterministic: the account kind's world + the row's sign
    decide the bucket (``SIGN_BUCKET``); an unknown kind falls through to
    ``None`` (the caller applies its own fallback — the category's bucket
    for unbound rows, null when nothing identifies a bucket). Shared by the
    import-time tag (:func:`api.services.derive.bucket_for` — the spine's
    classify stage delegates to it) and the ``seed_defaults`` legacy-row
    backfill (which re-runs it through
    :func:`api.pipeline.classify.bucket_for`, §12.7zzz slice 4) so the
    three can never drift.
    """
    world = SIGN_BUCKET.get(kind)
    if world is None:
        return None
    return world["+" if amount > 0 else "-"]


#: §12.7zd: the seeded rule pattern that claims Zelle deposits (money
#: arriving via Zelle — rent, gifts) as income. It must stay longer than
#: the bare ``"zelle"`` pattern (rules match by specificity first, so the
#: longer pattern wins on deposit rows) — see ``DEFAULT_MERCHANT_RULES``.
ZELLE_INCOME_PATTERN = "zelle payment from"

#: Idempotent priority re-point (§12.7zxi): a production DB seeded before
#: the priority was introduced still carries the row at priority 0 —
#: bump it to the seeded priority ONLY while the row matches the old
#: seeded shape (category Utilities + priority 0); a user-edited row
#: (different category OR a manually-set priority) is kept as-is.
_LEGACY_RULE_REPOINT_PRIORITY = {"gpc": 1}


#: Seeded merchant rules. The descriptions live in the bank statements the
#: user imports, so the rules make the category deterministic for each
#: merchant family (D10 transfer family + §12.7x spend families built from
#: the user's real BofA import). Idempotent insert; a user-edited rule
#: keeps its row. Matching is a case-insensitive substring of the lowered
#: description (``_suggest_category``), patterns sorted most-specific first.
DEFAULT_MERCHANT_RULES = (
    # D10 transfer family (pre-§12.7x). §12.7zd: the cash-withdrawal pair
    # ("withdrwl"/"atm") moved to the seeded ``Withdrawals`` category — an
    # ATM withdrawal is cash leaving the account for spending, not money
    # moving between own accounts, so it files under its own payment
    # category instead of Transfers.
    ("mobile pmt", "Transfers"),
    ("paid to", "Transfers"),
    # §12.7zm: the NewRez mortgage ACH rows ("Paid To - NewRez-Shellpoin
    # ACH Pmt Chk …") claim Mortgage, not Transfers. The pattern MUST be
    # longer than "paid to" (7 chars) — the rule sort tiebreaks equal
    # priority by pattern length descending, so "newrez" (6) would lose to
    # "paid to" on the same rows; "newrez-shellpoin" (16) wins outright.
    ("newrez-shellpoin", "Mortgage"),
    ("withdrwl", "Withdrawals"),
    ("atm", "Withdrawals"),
    # §12.7x grocery stores (the BofA import's PUBLIX/H MART/Merkato rows).
    ("publix", "Groceries"),
    ("h mart", "Groceries"),
    ("merkato", "Groceries"),
    ("yeshi mart", "Groceries"),
    ("kroger", "Groceries"),
    ("safeway", "Groceries"),
    ("aldi", "Groceries"),
    ("trader joe", "Groceries"),
    ("costco", "Groceries"),
    ("whole foods", "Groceries"),
    ("walmart", "Groceries"),
    # §12.7x gas / transport (the import's QT rows — user: "qt is gas").
    ("qt ", "Transportation"),
    ("quiktrip", "Transportation"),
    ("shell", "Transportation"),
    ("chevron", "Transportation"),
    ("exxon", "Transportation"),
    # NOTE: "mobil" is deliberately NOT a pattern — it's a substring of
    # "MOBILE PYMT" (the card payment, owned by "mobile pmt" → Transfers)
    # and of "MARTA- BREEZE MOBILE" (owned by "marta"); the user's real
    # rows never spell the gas station as "Mobil" ("qt "/"shell"/
    # "chevron"/"exxon"/"uber"/"lyft" cover every gas row in the data).
    ("uber", "Transportation"),
    ("lyft", "Transportation"),
    # §12.7x clothing/retail apparel (the import's Lowes/Dillards/T.J.Maxx).
    ("lowes", "Clothing"),
    ("dillards", "Clothing"),
    ("t.j. maxx", "Clothing"),
    ("tj maxx", "Clothing"),
    ("macys", "Clothing"),
    ("old navy", "Clothing"),
    ("gap ", "Clothing"),
    ("h&m", "Clothing"),
    ("zara", "Clothing"),
    ("ross ", "Clothing"),
    ("marshalls", "Clothing"),
    # §12.7x restaurants / food (the import's McDonald's/TST*/Square rows).
    ("mcdonald", "Food & Dining"),
    ("chick-fil", "Food & Dining"),
    ("chipotle", "Food & Dining"),
    ("starbucks", "Food & Dining"),
    ("tst*", "Food & Dining"),
    ("tous les jours", "Food & Dining"),
    ("pizza", "Food & Dining"),
    ("taco", "Food & Dining"),
    ("subway", "Food & Dining"),
    # §12.7x utilities (the import's Comcast/XFINITY row + the user's
    # Georgia utility payers: DeKalb County water, Georgia Natural Gas, GPC).
    ("comcast", "Utilities"),
    ("xfinity", "Utilities"),
    ("at&t", "Utilities"),
    ("verizon", "Utilities"),
    ("t-mobile", "Utilities"),
    ("dekalb", "Utilities"),
    ("georgia natural", "Utilities"),
    # §12.7zxi: the real GPC statement rows read "Paid To - Gpc Gpc EFT
    # Chk …" — they match BOTH this rule AND the D10 "paid to" → Transfers
    # rule, and the rule sort tiebreaks equal priority by pattern length
    # descending ("paid to" = 7 chars beats "gpc" = 3), so the utility row
    # used to derive as Transfers and the pairing pass then stamped it
    # "Transfer (unpaired)". PRIORITY breaks the tie before the length
    # tiebreak: "gpc" sits at priority 1, beating the priority-0 "paid to"
    # regardless of pattern length.
    ("gpc", "Utilities", 1),
    # §12.7y (the full statement scan): every family below was taken from
    # the user's real data — the 26 eStmt debit statements and the two
    # Capital One CSV exports (Amazon ×99, Spotify ×12, Kindercare ×41,
    # Airbnb, the airlines, the bank fees, Zelle).
    # §12.7y money movement (the debit statements' Zelle/scheduled payments).
    # §12.7zi: the BOA card's own payment family — "PAYMENT FROM CHK 5110"
    # and "ONLINE/MOBILE RECURRING FROM CHK 5110" are the checking account
    # paying the card down (money moving between own accounts), never
    # income; the 26 eStmt statements carry these rows in every period.
    # "zelle payment from" must stay LONGER than the bare "zelle" pattern so
    # the specificity sort keeps the Zelle deposit rows on the income side
    # (see below); the two new patterns below do not interact with it —
    # "payment from chk"/"recurring from chk" never occur inside a Zelle
    # description.
    ("payment from chk", "Transfers"),
    ("recurring from chk", "Transfers"),
    # §12.7zd: the two Zelle rows are split by shape — a Zelle DEPOSIT
    # ("Zelle payment from …", the rent/family credits) is money arriving
    # and counts as Other Income; a Zelle PAYMENT SENT stays a transfer
    # (the bare ``"zelle"`` pattern below). The longer "zelle payment
    # from" pattern wins on deposits because rules sort most-specific
    # first (``_suggest_category``).
    ("zelle payment from", "Other Income"),
    ("zelle", "Transfers"),
    ("scheduled payment", "Transfers"),
    # §12.7zd: the user's eStmt debit rows spell it "PMNT SENT … WUVISAAFT …" —
    # the substring "visaaft" covers the merchant without the W/U prefix.
    ("visaaft", "Debt Payments"),
    # §12.7y bank fees (the debit statements' maintenance/overdraft/NSF rows
    # + the Capital One "Fee/Interest Charge" label). "nsf" is deliberately
    # not a pattern: it's a substring of "transfer" and would hijack every
    # transfer row (the fixture's "Transfer From Shares" did exactly that).
    ("overdraft", "Bank Fees"),
    ("maintenance fee", "Bank Fees"),
    # §12.7y general retail (the Capital One "Merchandise" families — no
    # Merchandise alias, so the grocery rules keep beating these).
    ("amazon", "Shopping"),
    ("best buy", "Shopping"),
    ("ebay", "Shopping"),
    ("sams club", "Shopping"),
    ("sherwin", "Shopping"),
    ("samsung", "Shopping"),
    ("target", "Shopping"),
    ("wm supercenter", "Shopping"),
    # §12.7y recurring digital subscriptions (Spotify/Udemy et al.).
    ("spotify", "Subscriptions"),
    ("udemy", "Subscriptions"),
    ("netflix", "Subscriptions"),
    ("hulu", "Subscriptions"),
    ("disney", "Subscriptions"),
    ("youtube", "Subscriptions"),
    ("audible", "Subscriptions"),
    # §12.7y kids (the second Capital One export's Kindercare family).
    ("kindercare", "Kids"),
    ("childcare", "Kids"),
    # §12.7y travel (the "Airfare"/"Other Travel"/"Lodging" bank labels).
    ("airbnb", "Travel"),
    ("hotel", "Travel"),
    ("motel", "Travel"),
    ("airfare", "Travel"),
    ("turkish", "Travel"),
    ("spirit airl", "Travel"),
    ("ethiopian", "Travel"),
    ("expedia", "Travel"),
    ("marriott", "Travel"),
    ("hilton", "Travel"),
    # §12.7y transit (the Capital One template's MARTA rows).
    ("marta", "Transportation"),
    # §12.7y phone plans (Visible — the "Phone/Cable" label also carries
    # Spotify, so the rule keeps the bank label free for "new" proposals).
    ("visible", "Utilities"),
    # §12.7y food (the Capital One template's restaurant families).
    ("wendys", "Food & Dining"),
    ("grubhub", "Food & Dining"),
    ("panda express", "Food & Dining"),
    ("el authentico", "Food & Dining"),
    ("raduni", "Food & Dining"),
    ("wholefds", "Groceries"),
    ("eyrus food mart", "Groceries"),
    ("minimarket", "Groceries"),
    # §12.7y one-off income (the BANA class settlement credit).
    ("settlement", "Other Income"),
    # §12.7zj: the prod vocabulary's manual rules, promoted so a fresh DB
    # rebuilds the exact vocabulary ("keep" and "rebuild" agree). Every
    # family below came from the user's real statements across the earlier
    # sessions. Excluded deliberately: the retired "mobil" pattern (it
    # hijacks "MOBILE RECURRING FROM CHK" rows — §12.7zi) and the
    # Airfare/Lodging/Other Travel/Professional Services families (folded
    # into the seeded Travel / sign fallback — see the category notes).
    # "american airlines" targets the manual Airfare category in prod, so
    # the promoted row re-points it at Travel.
    ("7-eleven", "Food & Dining"),
    ("ach", "Transfers"),
    ("afrique", "Food & Dining"),
    ("american airlines", "Travel"),
    ("assurecare", "Salary"),
    ("bamas", "Food & Dining"),
    ("bank of america plaza", "Other Expenses"),
    ("blend co", "Food & Dining"),
    ("block&drum", "Food & Dining"),
    ("bmw", "Gas/Automotive"),
    ("bold mindz", "Merchandise"),
    ("burger", "Food & Dining"),
    ("cake culture", "Food & Dining"),
    ("car wash", "Gas/Automotive"),
    ("cash app", "Transfers"),
    ("cashreward", "Other Income"),
    ("chestnut place", "Housing"),
    ("cnfc", "Other Services"),
    ("colombian cravings", "Food & Dining"),
    ("commission coffee", "Food & Dining"),
    ("corner cup", "Food & Dining"),
    ("dairy queen", "Food & Dining"),
    ("des:p2p", "Other Income"),
    ("dividend", "Dividends & Interest"),
    ("dulce y salado", "Food & Dining"),
    ("dwr", "Utilities"),
    ("edelweiss", "Food & Dining"),
    ("el autentico", "Food & Dining"),
    ("fedex office", "Other Services"),
    ("first watch", "Food & Dining"),
    ("five below", "Shopping"),
    ("food terminal", "Food & Dining"),
    ("fooda", "Food & Dining"),
    ("foreign transaction fee", "Bank Fees"),
    ("glaze tea", "Food & Dining"),
    ("globalblue", "Refund"),
    ("goldbergs", "Food & Dining"),
    ("google one", "Subscriptions"),
    ("got cigars", "Merchandise"),
    ("gula", "Food & Dining"),
    ("hillbilly willie", "Merchandise"),
    ("home depot", "Housing"),
    ("homegoods", "Shopping"),
    ("hyderabad house", "Food & Dining"),
    ("iceny", "Food & Dining"),
    ("in-n-out", "Food & Dining"),
    ("inflight", "Food & Dining"),
    ("infosys", "Salary"),
    ("interest charged on balance transfers", "Fee/Interest Charge"),
    ("interest charged on bank cash", "Fee/Interest Charge"),
    ("interest charged on dir dep", "Fee/Interest Charge"),
    ("interest charged on purchases", "Fee/Interest Charge"),
    ("intl transaction fee", "Bank Fees"),
    ("kin coffee", "Food & Dining"),
    ("late fee", "Fee/Interest Charge"),
    ("lideta", "Other Services"),
    ("lunatic designs", "Merchandise"),
    ("manor at thorn", "Housing"),
    ("matcha", "Food & Dining"),
    ("mellow mushroom", "Food & Dining"),
    ("metro cafe", "Food & Dining"),
    ("molly tea", "Food & Dining"),
    ("nathans", "Food & Dining"),
    ("northside tavern", "Food & Dining"),
    ("panera bread", "Food & Dining"),
    ("perc", "Food & Dining"),
    ("planet smoothie", "Food & Dining"),
    ("playa bowls", "Food & Dining"),
    ("popeyes", "Food & Dining"),
    ("racetrac", "Gas/Automotive"),
    ("raceway", "Gas/Automotive"),
    ("restaurant & bar", "Food & Dining"),
    ("sabaraba", "Food & Dining"),
    ("salim emmanuel garcia", "Other Services"),
    ("shake shack", "Food & Dining"),
    ("speedway", "Groceries"),
    ("spondivits", "Other Expenses"),
    ("st germain", "Food & Dining"),
    ("stone mtn", "Entertainment"),
    ("sulit", "Food & Dining"),
    ("sunoco", "Gas/Automotive"),
    ("take 5", "Gas/Automotive"),
    ("tap on ponce", "Food & Dining"),
    ("thecarpark", "Transportation"),
    ("time cafe", "Food & Dining"),
    ("tjmaxx", "Shopping"),
    ("trailer1", "Food & Dining"),
    ("ups store", "Other Services"),
    ("willys", "Food & Dining"),
    ("zaxby", "Food & Dining"),
    ("zentea", "Food & Dining"),
    # §12.7zi follow-up: the spaced spelling — "kindercare" does not match
    # "KINDER CARE" (the space breaks the substring), so both shapes ship.
    ("kinder care", "Kids"),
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
                    name=name,
                    description=description,
                    is_income=is_income,
                    bucket=CATEGORY_BUCKETS.get(name, "payment"),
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
                bucket=CATEGORY_BUCKETS.get(transfer_name, "payment"),
            )
        )
    else:
        transfer.description = transfer_description
        transfer.is_transfer = True
        transfer.bucket = CATEGORY_BUCKETS.get(transfer_name, "payment")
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
                bucket=CATEGORY_BUCKETS.get(refund_name, "deposit"),
            )
        )
    else:
        refund.description = refund_description
        refund.is_income = True
        refund.sign_agnostic = True
        refund.bucket = CATEGORY_BUCKETS.get(refund_name, "deposit")
    # §12.7zd: the Withdrawals category is payment-side (cash ATM/debit
    # withdrawals file here instead of Transfers). Idempotent insert +
    # keep the description current, same as the other sign classes.
    withdrawals_name, withdrawals_description = WITHDRAWALS_CATEGORY
    withdrawals = categories_by_name.get(withdrawals_name)
    if withdrawals is None:
        db.add(
            FinancialCategory(
                name=withdrawals_name,
                description=withdrawals_description,
                is_income=False,
                bucket=CATEGORY_BUCKETS.get(withdrawals_name, "payment"),
            )
        )
    else:
        withdrawals.description = withdrawals_description
        withdrawals.bucket = CATEGORY_BUCKETS.get(withdrawals_name, "payment")
    # §12.7zo: every category the seed knows carries its bucket. A category
    # the user created keeps whatever bucket it has (or the derived default
    # ``create_category`` gives it); a seeded name always lands on the
    # assignment table's bucket — idempotent, last-writer-wins.
    for row in db.query(FinancialCategory).all():
        bucket = CATEGORY_BUCKETS.get(row.name)
        if bucket is not None:
            row.bucket = bucket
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

    # §12.7zxm: seed the "Refund" income source (idempotent — a name the
    # user already created, in any case, keeps its row; the case-insensitive
    # check mirrors the service's unique-name rule) and bind every UNBOUND
    # Refund-category transaction to it. The refund rows predate the source
    # (derivation only runs at commit), so the backfill is the only way
    # they get a source without a re-import. Idempotent: a bound row keeps
    # the user's binding.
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
    refund_txs = [
        tx
        for tx in db.query(Transaction).all()
        if tx.category.strip().casefold() == "refund" and tx.source_id is None
    ]
    for tx in refund_txs:
        tx.source_id = refund_source.id

    # §12.7zo + §12.7zq: backfill the legacy rows' bucket tag. The column
    # was added AFTER the first prod import, so every pre-existing
    # transaction still carries NULL. A row's bucket is deterministic from
    # its bound account's kind + the row's SIGN (:func:`sign_bucket` — the
    # same derivation the import-time tag uses, so the backfill and the
    # commit can never drift); unbound rows fall back to their category's
    # bucket. Manual entries stay null (nothing identified a bucket at
    # insert). Idempotent: a tagged row is never rewritten, so a user's
    # later re-tag survives.
    # §12.7zzz slice 4: the backfill re-runs the CLASSIFY stage (step 6 —
    # ``pipeline_classify.bucket_for``) over the legacy rows instead of
    # calling ``sign_bucket`` directly, so the seed's derivation and the
    # import paths' share ONE entry point. ``bucket_for``'s contract: the
    # bound account's kind + the row's sign (via ``SIGN_BUCKET``), else
    # the category's own bucket, else None.
    accounts_by_id = {row.id: row for row in db.query(Account).all()}
    category_buckets = {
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

    # §12.7zxo → §12.7zzy: the unpaired transfer rows KEEP their account.
    # §12.7zxo had cleared every still-unpaired transfer row's binding
    # ("all transfers that are unpaired should be unbound" — the binding
    # carried no cross-account meaning), but the 2026-12-27 user ask
    # reversed it: "I was expecting to always have an account no matter
    # what" — a deposit into the credit card is true on its own (the card
    # received money), so the import's resolved account stays. The binding
    # is now RETAINED and the row's transfer status reads off the STRUCTURE
    # (``transfer_pair_id`` null → the Unpaired Leg/Bound labels); the user
    # re-binds through the Banking-settings card only when they want a
    # different account. Prod's 20 unpaired Capital One rows predate the
    # reversal — the re-bind backfill below restores them (idempotent: a
    # row already bound keeps its binding; the institution FK is the
    # unambiguous source — the card-payment family's rows all carry the
    # Capital One institution id).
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
        # The re-bind: the row's stamped institution resolves to the ONE
        # account of that institution (the card-payment family's rows all
        # carry the Capital One institution id; when the institution is
        # missing or matches several accounts, the row stays unbound — the
        # Banking-settings card is the escape hatch, never a guess).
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
            # The bucket re-tags against the NEW binding's kind + sign
            # (the same ``sign_bucket`` derivation the commit uses): the
            # unbind-era backfill already tagged these rows from their
            # CATEGORY (Transfers → payment), and that tag described the
            # unpaired state — the card-payment family's +2000 inflows
            # belong to the card's world (deposit), so the re-bind
            # re-tags them whenever the kind+sign derivation has an
            # answer. Only the account's own SIGN_BUCKET table can
            # re-tag; a kind outside it leaves the row's bucket alone.
            # §12.7zzz slice 4: the re-tag re-runs the CLASSIFY stage
            # (step 6 — ``pipeline_classify.bucket_for``) over the NEW
            # binding, so the seed's derivation shares ONE entry point
            # with the import paths (the kind+sign answer is identical —
            # ``bucket_for``'s bound-account branch IS ``sign_bucket``).
            rebucketed = pipeline_classify.bucket_for(
                candidates[0], tx.amount, None
            )
            if rebucketed is not None:
                tx.bucket = rebucketed

    # D10: seed the transfer-family merchant rules (mobile pmt / paid to →
    # Transfers) + the §12.7zd withdrawal family (withdrwl / atm →
    # Withdrawals) + the Zelle-deposit income rule. Idempotent: a rule the
    # user already created (or edited) keeps its row; only missing patterns
    # insert — EXCEPT the two legacy re-pointed patterns below, whose
    # production rows still carry the old "Transfers" target.
    existing_rules = {
        row.pattern: row
        for row in db.query(MerchantRule).all()
    }
    # §12.7zd: the legacy re-point — a rule whose row still carries the
    # OLD seeded target gets moved to the NEW seeded one (the user only
    # keeps a manual edit when the row's category differs from BOTH the
    # old and the new target). The "zelle payment from" income rule is a
    # fresh insert; the bare "zelle" → Transfers row stays untouched.
    _LEGACY_RULE_REPOINT = {
        "withdrwl": ("Transfers", "Withdrawals"),
        "atm": ("Transfers", "Withdrawals"),
        # §12.7zi: "mobil" was retired from the seed (a substring of
        # "MOBILE PYMT"/"MOBILE RECURRING FROM CHK"/"MARTA- BREEZE MOBILE"),
        # but a DB seeded before the retirement still carries the row and it
        # hijacks the recurring-payment rows. Re-point it to Shopping: the
        # sign-aware chain (§12.7zi) demotes the mismatched positive rows
        # anyway, and a real gas row ("MOBIL OIL") keeps Transportation via
        # the other seeded gas patterns when one matches.
        "mobil": ("Transportation", "Shopping"),
    }
    for entry in DEFAULT_MERCHANT_RULES:
        pattern, category = entry[0], entry[1]
        # §12.7zxi: the tuple entries are ``(pattern, category)``; the
        # priority-carrying ones append the priority as a third element
        # (least invasive: the loop reads it explicitly instead of widening
        # every pair to a triple).
        priority = int(entry[2]) if len(entry) > 2 else 0
        # The OLD seeded shape a legacy row must still carry for the
        # priority re-point below to touch it: the seeded category at
        # priority 0. ``_LEGACY_RULE_REPOINT`` already migrated its row's
        # category, so a pattern present there checks the NEW category.
        old_shape_category = category
        repoint = _LEGACY_RULE_REPOINT.get(pattern)
        if repoint is not None:
            old_shape_category = repoint[1]
        existing = existing_rules.get(pattern)
        if existing is not None:
            if repoint is not None and existing.category == repoint[0]:
                existing.category = repoint[1]
            # §12.7zxi: the idempotent priority re-point — a legacy DB row
            # still carrying the OLD seeded shape (the seeded category at
            # priority 0) converges on the seeded priority; a user-edited
            # row (a different category OR a manually-set priority) is kept.
            repoint_priority = _LEGACY_RULE_REPOINT_PRIORITY.get(pattern)
            if (
                repoint_priority is not None
                and existing.priority == 0
                and existing.category == old_shape_category
            ):
                existing.priority = repoint_priority
            continue
        if db.query(FinancialCategory.id).filter_by(name=category).first() is None:
            continue
        db.add(MerchantRule(pattern=pattern, category=category, priority=priority))
