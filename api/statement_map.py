"""The declarative statement section map (slice A of the mortgage re-architecture).

One module of PURE DATA plus a pure render function — no session, no
pydantic, no LLM. Each statement kind carries a :class:`SectionMap`: the
statement sections that feed which fields/rows, rendered into the extraction
prompts (``render_sections``) so the model reads the whole document and
matches each heading to its map entry. The map is GUIDANCE only — the
shape-reconciler (``process_doc._reconcile_shape``) stays the backstop that
repairs a wrong shape deterministically.

The point of the mortgage map: the due-payment fields
(``total_payment``/``principal``/``interest``/``escrow``) come from the
Payment Summary section ONLY — a year-to-date or history-table figure
must never fill them (the reported bug: the LLM shoveled YTD history sums
into the summary fields and the sum-check warning fired on history
figures masquerading as the current payment's breakdown). The past
payments now have their own home (``LoanFields.payment_history``).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Tuple


@dataclass(frozen=True)
class Section:
    """One statement section and what it feeds.

    ``heading`` is the section heading the statement prints (a single
    heading names the section; the render lists the alternates with "/").
    ``feeds`` is the human-readable description of the fields/rows the
    section fills — it rides the prompt verbatim.
    """

    heading: str
    feeds: str


@dataclass(frozen=True)
class SectionMap:
    """The per-kind map: the document kind + its sections + its rules.

    ``rules`` are the per-kind guidance lines (the map's contract beyond
    the heading table — e.g. the mortgage "a history figure NEVER fills
    the due-payment fields" line). Both ride :func:`render_sections`.
    """

    kind: str
    sections: Tuple[Section, ...]
    rules: Tuple[str, ...]


def render_sections(section_map: SectionMap) -> str:
    """Render one section map into the extraction prompt's paragraph.

    The rendered text is terse by design — it rides the prompt: an
    instruction line, the heading → feeds table, then the rule lines.
    Returns "" for a map with no sections (the caller skips it).
    """
    if not section_map.sections:
        return ""
    lines = [
        "The statement has these sections. Read the WHOLE document and "
        "match each section heading to its map:"
    ]
    lines.extend(f"  - {section.heading} -> {section.feeds}." for section in section_map.sections)
    lines.extend(section_map.rules)
    return " ".join(lines)


MORTGAGE_MAP = SectionMap(
    kind="mortgage",
    sections=(
        Section(
            heading="Account Summary / Loan Information",
            feeds=(
                "loan_number, remaining_balance, interest_rate_percent "
                "and due_day"
            ),
        ),
        Section(
            heading="Payment Summary / Amount Due / Regular Monthly Payment",
            feeds=(
                "the due-payment fields only: total_payment, principal, "
                "interest, escrow"
            ),
        ),
        Section(
            heading=(
                "Past Payments Breakdown (\"Paid Last Month\" / \"Paid Year "
                "to Date\") / Payment History / Transaction Ledger"
            ),
            feeds=(
                "payment_history[] — one row per past payment. The "
                "\"Paid Last Month\" column's per-component figures "
                "(Principal / Interest / Escrow / Total) become one row: "
                "principal = that column's Principal, interest = that "
                "column's Interest, escrow = that column's Escrow, total "
                "= that column's Total, payment_date = the statement's "
                "last payment date (the Transaction Activity's latest "
                "payment line, else the statement date). The \"Paid Year "
                "to Date\" column is the year-to-date totals: "
                "ytd_principal = its Principal, ytd_interest = its "
                "Interest, ytd_escrow = its Escrow, ytd_total = its "
                "Total — the YTD figures never fill the row's own "
                "last-month fields and are never their own row."
            ),
        ),
        Section(
            heading="Account Information / Outstanding Principal / Maturity Date",
            feeds=(
                "maturity_date — the loan's maturity date (ISO) when the "
                "section prints one; the section's other figures "
                "(outstanding principal, escrow/reserve balances, property "
                "address, due date) are display-only — no schema field."
            ),
        ),
        Section(
            heading=(
                "Transaction Activity (e.g. \"Transaction Activity "
                "(11/03/2026 - 12/04/2026)\")"
            ),
            feeds=(
                "activity_rows[] — one row per activity line (Date, "
                "Description, Charges, Payments). The section's date-range "
                "heading is context, never a row; a subtotal line is NOT "
                "a transaction."
            ),
        ),
        Section(
            heading="Borrower / Property / Escrow Analysis",
            feeds="display-only; no schema field — ignore",
        ),
    ),
    rules=(
        "A year-to-date or history-table figure NEVER fills the "
        "due-payment fields — total_payment, principal, interest and "
        "escrow come from the Payment Summary section only.",
        "When the statement prints NO payment-history section (no past "
        "payments breakdown, no transaction ledger), payment_history is "
        "an EMPTY list — never synthesize a row from the Payment Summary "
        "or the Account Information.",
        "When the statement prints NO Transaction Activity section, "
        "activity_rows is an EMPTY list — never synthesize a row from "
        "the Past Payments Breakdown.",
    ),
)

BANK_MAP = SectionMap(
    kind="bank_statement",
    sections=(
        Section(
            heading="<per-account heading> (e.g. \"EveryDay Checking - 7077096985\")",
            feeds=(
                "rows[] — that account's transactions, each row stamped "
                "with its own section heading"
            ),
        ),
        Section(
            heading="Ending balance / summary block",
            feeds=(
                "ending_balance + ending_balance_date — NOT a transaction "
                "row"
            ),
        ),
    ),
    rules=(
        "Each transaction section feeds rows[] with the section heading "
        "as its account stamp; the summary block feeds ending_balance "
        "and is never a row.",
    ),
)

CARD_MAP = SectionMap(
    kind="credit_card",
    sections=(
        Section(
            heading="Account Summary",
            feeds="the payment-due amount and the current balance",
        ),
        Section(
            heading="Transaction sections (Purchases / Payments and Other "
            "Credits)",
            feeds="rows[] — the transaction lines",
        ),
    ),
    rules=(
        "Summary totals are not rows; on a credit-card statement "
        "purchases/charges are NEGATIVE and payments/credits POSITIVE.",
    ),
)

W2_MAP = SectionMap(
    kind="w2",
    sections=(
        Section(
            heading="Box table",
            feeds="the box1..box17 fields",
        ),
        Section(
            heading="Employer block",
            feeds="employer, ein and the box15/16/17 state",
        ),
    ),
    rules=(
        "A pay-stub header or a YTD summary box is not the W-2 and "
        "never fills the boxes.",
    ),
)

TAX1099_MAP = SectionMap(
    kind="tax_1099",
    sections=(
        Section(
            heading="Box table",
            feeds="the form's box fields (interest_income, "
            "federal_withheld, ordinary/qualified_dividends)",
        ),
        Section(
            heading="Payer block",
            feeds="payer and tin",
        ),
    ),
    rules=(
        "Only the boxes of THIS form (the form name on the document) "
        "fill the fields; a companion 1099's boxes never do.",
    ),
)

#: The per-kind registry — the prompt builders look their kind up here.
MAPS_BY_KIND: Dict[str, SectionMap] = {
    section_map.kind: section_map
    for section_map in (MORTGAGE_MAP, BANK_MAP, CARD_MAP, W2_MAP, TAX1099_MAP)
}
