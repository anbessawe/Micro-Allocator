"""Seed defaults for ledger state and financial tracker categories.

§12.7zzz5: pure IDEMPOTENT VOCABULARY only — the state KV rows, the
categories, the aliases, the merchant-rule INSERTS. The one-shot data
backfills (the refund-source bind, the legacy bucket backfill, the
institution re-bind, the legacy-rule re-point) live in
:mod:`api.backfills` (``run_backfills`` runs after ``seed_defaults`` in
``init_db``), and the pure constants (``CATEGORY_BUCKETS``, ``SIGN_BUCKET``,
``KIND_LABELS``, the label normalizer) live in :mod:`api.vocabulary` —
this module imports FROM both.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from api import vocabulary
from api.models import FinancialCategory, KVState, MerchantRule

#: §12.7zzz5: the pure vocabulary (``CATEGORY_BUCKETS`` + the label
#: normalizer) moved to ``api.vocabulary`` — the seed imports FROM it
#: instead of owning it, and the last seed→service dependency
#: (``category_alias_key``) is gone. The ONE-SHOT DATA backfills moved to
#: ``api.backfills`` (``run_backfills`` runs after ``seed_defaults`` in
#: ``init_db``), so ``seed_defaults`` is pure idempotent vocabulary.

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

#: §12.7zd: the seeded rule pattern that claims Zelle deposits (money
#: arriving via Zelle — rent, gifts) as income. It must stay longer than
#: the bare ``"zelle"`` pattern (rules match by specificity first, so the
#: longer pattern wins on deposit rows) — see ``DEFAULT_MERCHANT_RULES``.
ZELLE_INCOME_PATTERN = "zelle payment from"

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
                    bucket=vocabulary.CATEGORY_BUCKETS.get(name, "payment"),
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
                bucket=vocabulary.CATEGORY_BUCKETS.get(transfer_name, "payment"),
            )
        )
    else:
        transfer.description = transfer_description
        transfer.is_transfer = True
        transfer.bucket = vocabulary.CATEGORY_BUCKETS.get(transfer_name, "payment")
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
                bucket=vocabulary.CATEGORY_BUCKETS.get(refund_name, "deposit"),
            )
        )
    else:
        refund.description = refund_description
        refund.is_income = True
        refund.sign_agnostic = True
        refund.bucket = vocabulary.CATEGORY_BUCKETS.get(refund_name, "deposit")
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
                bucket=vocabulary.CATEGORY_BUCKETS.get(withdrawals_name, "payment"),
            )
        )
    else:
        withdrawals.description = withdrawals_description
        withdrawals.bucket = vocabulary.CATEGORY_BUCKETS.get(withdrawals_name, "payment")
    # §12.7zo: every category the seed knows carries its bucket. A category
    # the user created keeps whatever bucket it has (or the derived default
    # ``create_category`` gives it); a seeded name always lands on the
    # assignment table's bucket — idempotent, last-writer-wins.
    for row in db.query(FinancialCategory).all():
        bucket = vocabulary.CATEGORY_BUCKETS.get(row.name)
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
        key = vocabulary.category_alias_key(bank_label)
        if db.query(FinancialCategory.id).filter_by(name=target).first() is not None:
            raw_map[key] = {"bank_category": bank_label, "category": target}
    serialized = json.dumps(raw_map, sort_keys=True)
    if alias_row is None:
        db.add(KVState(key=ALIASES_KEY, value=serialized))
    else:
        alias_row.value = serialized

    # §12.7zzz5: the four ONE-SHOT data backfills moved to
    # ``api.backfills.run_backfills`` (it runs after ``seed_defaults`` in
    # ``init_db``) — the refund-source bind, the legacy bucket backfill, the
    # institution re-bind and the legacy-rule re-point. ``seed_defaults``
    # stays pure idempotent vocabulary.

    # D10: seed the transfer-family merchant rules (mobile pmt / paid to →
    # Transfers) + the §12.7zd withdrawal family (withdrwl / atm →
    # Withdrawals) + the Zelle-deposit income rule. Idempotent: a rule the
    # user already created (or edited) keeps its row; only missing patterns
    # insert — EXCEPT the two legacy re-pointed patterns below, whose
    # production rows still carry the old "Transfers" target.
    # §12.7zd/zi/zxi: the legacy re-points (the category target + the gpc
    # priority) moved to ``api.backfills.repoint_legacy_rules`` — it runs
    # AFTER this insert pass, so a legacy row still carrying the OLD
    # seeded target converges on the NEW one there. The insert loop keeps
    # only the INSERT path: a rule the user already created (or edited)
    # keeps its row.
    existing_rules = {
        row.pattern: row
        for row in db.query(MerchantRule).all()
    }
    for entry in DEFAULT_MERCHANT_RULES:
        pattern, category = entry[0], entry[1]
        # §12.7zxi: the tuple entries are ``(pattern, category)``; the
        # priority-carrying ones append the priority as a third element
        # (least invasive: the loop reads it explicitly instead of widening
        # every pair to a triple).
        priority = int(entry[2]) if len(entry) > 2 else 0
        if pattern in existing_rules:
            continue
        if db.query(FinancialCategory.id).filter_by(name=category).first() is None:
            continue
        db.add(MerchantRule(pattern=pattern, category=category, priority=priority))
