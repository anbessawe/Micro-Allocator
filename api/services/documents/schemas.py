"""The document extraction Pydantic schemas (the LLM's output shapes).

§12.7zzz12: MOVED from ``api/services/process_doc.py`` — the seven
extraction models (W2Fields, Tax1099Fields, PaymentHistoryRow,
ActivityRow, LoanFields, BankRow, BankStatementFields) + the two
error types. Every field description is the extraction contract
(it rides ``model_json_schema()`` into the prompt).
"""

from __future__ import annotations


from decimal import Decimal
from typing import List, Literal, Optional

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
)

class DocumentPreviewError(ValueError):
    """Raised when a document cannot be previewed (maps to HTTP 400)."""


class EditedFieldsError(DocumentPreviewError):
    """Raised when client-edited fields fail validation (maps to HTTP 422)."""



_W2_MONEY_FIELDS = (
    "box1_wages",
    "box2_federal_withheld",
    "box3_ss_wages",
    "box4_ss_tax",
    "box5_medicare_wages",
    "box6_medicare_tax",
    "box16_state_wages",
    "box17_state_tax",
)
#: Money fields on :class:`Tax1099Fields`, quantized to cents like W-2 boxes.
_TAX1099_MONEY_FIELDS = (
    "interest_income",
    "federal_withheld",
    "ordinary_dividends",
    "qualified_dividends",
)

_MORTGAGE_MONEY_FIELDS = (
    "total_payment",
    "principal",
    "interest",
    "escrow",
    "remaining_balance",
)
#: §slice A: the money fields on :class:`PaymentHistoryRow`, quantized to
#: cents like every other money field (the ``payment_date`` is not money —
#: it rides the statement-date parse instead). §12.7zxn added the three
#: year-to-date columns of the "Paid Year to Date" breakdown; §12.7zvw
#: renamed the two last-month legs onto their true names (``principal`` /
#: ``interest``) and added the YTD interest home.
_PAYMENT_HISTORY_MONEY_FIELDS = (
    "principal",
    "interest",
    "escrow",
    "total",
    "ytd_interest",
    "ytd_principal",
    "ytd_escrow",
    "ytd_total",
)

class W2Fields(BaseModel):
    """Canonical item: ONE Form W-2, extracted (§12.7zw).

    The LLM fills this shape — the field descriptions ARE the extraction
    contract (they ride ``model_json_schema()`` into the prompt); the
    per-kind prompt carries only the cross-cutting conventions (the money
    encoding). A non-instance (a pay-stub header, a YTD summary box) is
    not a W-2 and is never emitted.
    """

    model_config = ConfigDict(extra="ignore")

    employer: str = Field(description="The issuing employer's name.")
    ein: str = Field(
        default="",
        description="The employer's EIN, formatted as NN-NNNNNNN; null when absent.",
    )
    tax_year: int = Field(description="The W-2's tax year (a 4-digit year).")
    box1_wages: Optional[Decimal] = Field(
        default=None, description="Box 1 — federal taxable wages, or null when absent."
    )
    box2_federal_withheld: Optional[Decimal] = Field(
        default=None, description="Box 2 — federal income tax withheld, or null."
    )
    box3_ss_wages: Optional[Decimal] = Field(
        default=None, description="Box 3 — Social Security wages, or null."
    )
    box4_ss_tax: Optional[Decimal] = Field(
        default=None, description="Box 4 — Social Security tax withheld, or null."
    )
    box5_medicare_wages: Optional[Decimal] = Field(
        default=None, description="Box 5 — Medicare wages, or null."
    )
    box6_medicare_tax: Optional[Decimal] = Field(
        default=None, description="Box 6 — Medicare tax withheld, or null."
    )
    box16_state_wages: Optional[Decimal] = Field(
        default=None, description="Box 16 — state wages, or null."
    )
    box17_state_tax: Optional[Decimal] = Field(
        default=None, description="Box 17 — state income tax withheld, or null."
    )
    state: str = Field(
        default="",
        description="The 2-letter state code from box 15/16/17; null when absent.",
    )

    @field_validator("ein", "state", mode="before")
    @classmethod
    def _none_to_empty(cls, value: object) -> object:
        """Accept a cleared optional text field sent as JSON null."""
        return "" if value is None else value


class Tax1099Fields(BaseModel):
    """Canonical item: ONE Form 1099-INT or 1099-DIV extraction (§12.7zw).

    The LLM fills this shape — the field descriptions ARE the extraction
    contract (they ride ``model_json_schema()`` into the prompt); the
    per-kind prompt carries only the cross-cutting conventions (the money
    encoding).
    """

    model_config = ConfigDict(extra="ignore")

    form: Literal["1099-INT", "1099-DIV"] = Field(
        description="Which 1099 form this is — exactly \"1099-INT\" or \"1099-DIV\"."
    )
    #: Issuer (broker/bank name); stored in ``tax_documents.issuer``.
    payer: str = Field(description="The issuing payer/broker/bank name.")
    #: Payer TIN; stored in ``tax_documents.ein``.
    tin: str = Field(
        default="",
        description="The payer's TIN; null when absent.",
    )
    tax_year: int = Field(description="The 1099's tax year (a 4-digit year).")
    #: 1099-INT box 1 (interest income).
    interest_income: Optional[Decimal] = Field(
        default=None,
        description="1099-INT box 1 (interest income), or null when absent.",
    )
    #: 1099-INT box 4 / 1099-DIV box 7 (federal tax withheld).
    federal_withheld: Optional[Decimal] = Field(
        default=None,
        description="1099-INT box 4 / 1099-DIV box 7 (federal tax withheld), or null.",
    )
    #: 1099-DIV box 1a (ordinary dividends).
    ordinary_dividends: Optional[Decimal] = Field(
        default=None,
        description="1099-DIV box 1a (ordinary dividends), or null.",
    )
    #: 1099-DIV box 2a (qualified dividends).
    qualified_dividends: Optional[Decimal] = Field(
        default=None,
        description="1099-DIV box 2a (qualified dividends), or null.",
    )

    @field_validator("tin", mode="before")
    @classmethod
    def _none_to_empty(cls, value: object) -> object:
        """Accept a cleared optional text field sent as JSON null."""
        return "" if value is None else value


class PaymentHistoryRow(BaseModel):
    """Canonical item: ONE past-payment line of a mortgage statement (§slice A).

    The statement's Payment History / Transaction Ledger section lands here
    — its own home — instead of year-to-date history sums masquerading as
    the current payment's breakdown (the fields the LLM used to shoveel
    them into now come from the Payment Summary section ONLY, per
    :data:`api.statement_map.MORTGAGE_MAP`). The field descriptions ARE
    the extraction contract (they ride ``model_json_schema()`` into the
    prompt). Money is a decimal string or null; dates are ISO strings or
    null — a row a statement never prints stays null.
    """

    model_config = ConfigDict(extra="ignore")

    payment_date: Optional[str] = Field(
        default=None,
        description=(
            "The payment date as ISO (YYYY-MM-DD); null when the statement "
            "shows no date for the row."
        ),
    )
    principal: Optional[Decimal] = Field(
        default=None,
        description=(
            "The row's last-month PRINCIPAL figure (the breakdown's "
            "\"Paid Last Month\" Principal column); null when the row "
            "shows none."
        ),
    )
    interest: Optional[Decimal] = Field(
        default=None,
        description=(
            "The row's last-month INTEREST figure (the breakdown's "
            "\"Paid Last Month\" Interest column); null when the row "
            "shows none."
        ),
    )
    escrow: Optional[Decimal] = Field(
        default=None,
        description="The row's escrow/taxes+insurance amount, or null.",
    )
    total: Optional[Decimal] = Field(
        default=None,
        description="The row's total payment amount, or null.",
    )
    ytd_interest: Optional[Decimal] = Field(
        default=None,
        description=(
            "The year-to-date INTEREST paid (the breakdown's \"Paid Year "
            "to Date\" Interest figure); null when the row shows none."
        ),
    )
    #: §12.7zxn: the statement's "Paid Year to Date" column figures. The
    #: NewRez/NFCU breakdowns print BOTH columns side by side — the last
    #: month's per-component figures (the row's own fields) AND the
    #: year-to-date totals; before this slice the YTD column was dropped
    #: entirely (the user: "you can see the YTD is 17,935.77 and it's
    #: ignoring that").
    ytd_principal: Optional[Decimal] = Field(
        default=None,
        description=(
            "The year-to-date PRINCIPAL paid (the breakdown's \"Paid Year "
            "to Date\" Principal figure); null when the row shows none."
        ),
    )
    ytd_escrow: Optional[Decimal] = Field(
        default=None,
        description=(
            "The year-to-date ESCROW paid (the breakdown's \"Paid Year to "
            "Date\" Escrow figure); null when the row shows none."
        ),
    )
    ytd_total: Optional[Decimal] = Field(
        default=None,
        description=(
            "The year-to-date TOTAL paid (the breakdown's \"Paid Year to "
            "Date\" Total figure); null when the row shows none."
        ),
    )

    @field_validator("payment_date", mode="before")
    @classmethod
    def _none_to_none(cls, value: object) -> Optional[str]:
        """Coerce a cleared date cell sent as JSON null to ``None``."""
        return None if value is None else str(value)


class ActivityRow(BaseModel):
    """Canonical item: ONE line of a mortgage statement's Transaction
    Activity section (§12.7zxn).

    The statement's Transaction Activity ledger (e.g. NewRez's
    "Transaction Activity (11/03/2026 - 12/04/2026)" block — Date /
    Description / Charges / Payments) lands here instead of vanishing.
    The field descriptions ARE the extraction contract (they ride
    ``model_json_schema()`` into the prompt). Charges and Payments are
    decimal strings or null; the Charges column is money OUT (the
    payment the servicer applied) and Payments is money IN — per the
    statement's own column headers, not a sign convention.
    """

    model_config = ConfigDict(extra="ignore")

    date: Optional[str] = Field(
        default=None,
        description=(
            "The activity line's date as ISO (YYYY-MM-DD); null when the "
            "line shows no date."
        ),
    )
    description: str = Field(
        default="",
        description="The activity line's description as printed.",
    )
    charges: Optional[Decimal] = Field(
        default=None,
        description=(
            "The line's Charges amount (money applied out of the loan, "
            "e.g. a Regular Payment); null when the line shows none."
        ),
    )
    payments: Optional[Decimal] = Field(
        default=None,
        description=(
            "The line's Payments amount (money paid IN by the borrower); "
            "null when the line shows none."
        ),
    )

    @field_validator("date", mode="before")
    @classmethod
    def _none_to_none(cls, value: object) -> Optional[str]:
        """Coerce a cleared date cell sent as JSON null to ``None``."""
        return None if value is None else str(value)

    @field_validator("description", mode="before")
    @classmethod
    def _none_to_empty(cls, value: object) -> object:
        """Coerce a JSON null description to the empty string."""
        return "" if value is None else value


class LoanFields(BaseModel):
    """Canonical item: ONE loan statement's summary (§12.7zw, §slice A;
    §12.7zpq slice B: the LOAN family — mortgage / auto / student / card
    loan all share this shape, ``loan_type`` names the kind).

    The LLM fills this shape — the field descriptions ARE the extraction
    contract (they ride ``model_json_schema()`` into the prompt); the
    per-kind prompt carries only the cross-cutting conventions (the money
    encoding) + the section map (which statement section feeds which
    field). A payment-schedule line is not the statement summary and is
    never emitted as one; the past payments live in
    :attr:`payment_history`, never in the due-payment fields.
    """

    model_config = ConfigDict(extra="ignore")

    lender: str = Field(description="The loan's lender/servicer name.")
    #: §12.7zpq (slice B): the loan family the statement belongs to.
    loan_type: Literal["mortgage", "auto", "student", "card"] = Field(
        default="mortgage",
        description=(
            "The loan family the statement is: \"mortgage\", \"auto\", "
            "\"student\" or \"card\". Read it from the statement's own "
            "wording (\"Your Loan\"/\"Auto Loan\"/\"Student Loan\"/"
            "\"Card\"); default to \"mortgage\" when the statement never "
            "says."
        ),
    )
    loan_number: str = Field(
        default="", description="The loan number; null when absent."
    )
    #: ISO date string or null.
    statement_date: Optional[str] = Field(
        default=None,
        description="The statement date as ISO (YYYY-MM-DD); null when absent.",
    )
    due_day: Optional[int] = Field(
        default=None, description="The monthly due day (1-31); null when absent."
    )
    total_payment: Optional[Decimal] = Field(
        default=None,
        description=(
            "The total monthly payment — the statement's 'Regular Monthly "
            "Payment', 'Payment Due', 'Total Due' or 'TOTAL' amount; null "
            "when the statement shows no payment amount."
        ),
    )
    principal: Optional[Decimal] = Field(
        default=None, description="The principal portion, or null."
    )
    interest: Optional[Decimal] = Field(
        default=None,
        description=(
            "The interest portion of the payment; when the statement shows "
            "no breakdown, the 'Current Year Interest Paid' (year-to-date "
            "interest) amount; null when absent."
        ),
    )
    escrow: Optional[Decimal] = Field(
        default=None, description="The escrow/taxes+insurance portion, or null."
    )
    remaining_balance: Optional[Decimal] = Field(
        default=None, description="The remaining principal balance, or null."
    )
    interest_rate_percent: Optional[Decimal] = Field(
        default=None,
        description="The interest rate as a percent (e.g. 6.5 for 6.5%), or null.",
    )
    #: §slice A: the statement's past-payments breakdown — the Payment
    #: History / Transaction Ledger rows. A declared field on the model,
    #: so the §11.5a edited-fields path (which validates the client's
    #: full fields object against it) accepts the list instead of
    #: dropping it through ``extra="ignore"``.
    payment_history: List[PaymentHistoryRow] = Field(
        default_factory=list,
        description=(
            "The statement's past-payment history — one row per payment "
            "from the Payment History / Transaction Ledger section. NOT "
            "the due-payment summary: a year-to-date or history figure "
            "never fills total_payment/principal/interest/escrow."
        ),
    )
    #: §12.7zxn: the loan's maturity date (the Account Information
    #: section's "Maturity Date" line, e.g. NewRez's 12/01/2049). A
    #: declared field so the edited-fields path accepts it.
    maturity_date: Optional[str] = Field(
        default=None,
        description=(
            "The loan's maturity date as ISO (YYYY-MM-DD) from the "
            "Account Information section's \"Maturity Date\" line; null "
            "when the statement shows none."
        ),
    )
    #: §12.7zxn: the statement's Transaction Activity ledger rows
    #: (Date / Description / Charges / Payments). A declared field so
    #: the edited-fields path accepts the list.
    activity_rows: List[ActivityRow] = Field(
        default_factory=list,
        description=(
            "The statement's Transaction Activity lines — one row per "
            "activity line (date, description, charges, payments). The "
            "section's date-range heading is context, never a row."
        ),
    )

    @field_validator("loan_number", mode="before")
    @classmethod
    def _none_to_empty(cls, value: object) -> object:
        """Accept a cleared optional text field sent as JSON null."""
        return "" if value is None else value

    @field_validator("loan_type", mode="before")
    @classmethod
    def _normalize_loan_type(cls, value: object) -> object:
        """§12.7zpq (slice B): the loan family normalizes BEFORE the
        ``Literal`` narrows it — a case/whitespace variant of a known
        kind reads as that kind; an unknown word degrades to the
        "mortgage" default (the extraction never fails the extraction).
        A null (the model emitted the key cleared) reads as the default."""
        if value is None:
            return "mortgage"
        loan_type = " ".join(str(value).lower().split())
        return loan_type if loan_type in ("mortgage", "auto", "student", "card") else "mortgage"

    @field_validator("payment_history", mode="before")
    @classmethod
    def _none_to_empty_history(cls, value: object) -> object:
        """Accept a cleared history list sent as JSON null."""
        return [] if value is None else value

    @field_validator("activity_rows", mode="before")
    @classmethod
    def _none_to_empty_activity(cls, value: object) -> object:
        """Accept a cleared activity list sent as JSON null (§12.7zxn)."""
        return [] if value is None else value


class BankRow(BaseModel):
    """Canonical item: ONE transaction line of a bank statement (§12.7zw).

    The LLM fills this shape — the field descriptions ARE the extraction
    contract (they ride ``model_json_schema()`` into the prompt). A row is
    an instance only when it carries its OWN economic event: a section
    heading, a subtotal, a summary block or a line that merely DUPLICATES
    an already-listed line's date + amount (a detail echo — e.g. a bare
    "ACH" under a listed transfer) is NOT a transaction and is never
    emitted. :func:`bank_warnings` flags the remaining suspicious echoes
    deterministically, so a missed one surfaces in review instead of
    importing silently.

    ``date`` / ``description`` / ``amount`` / ``account`` coerce a JSON
    null to the empty string: the LLM intermittently emits ``amount: null``
    for balance-summary rows, and one such row must never fail the whole
    extraction. :func:`bank_warnings` flags the empty cells and
    :func:`_commit_bank` skips the row (with a warning) — no bad row is
    ever silently imported.

    ``account`` is the row's own account label on a combined multi-account
    statement (e.g. ``EveryDay Checking - 7077096985``); blank on
    single-account statements, where the statement-level
    :attr:`BankStatementFields.account` applies.
    """

    date: str = Field(
        default="",
        description="The transaction date as ISO (YYYY-MM-DD).",
    )
    description: str = Field(
        default="",
        description="The transaction's description as printed on the statement.",
    )
    amount: str = Field(
        default="",
        description=(
            "The signed amount as a decimal string; negative = debit (money "
            "out), positive = credit (money in). On a credit-card statement "
            "purchases/charges are NEGATIVE and payments/credits POSITIVE, "
            "matching this convention even when the statement prints them "
            "the other way."
        ),
    )
    running_balance: Optional[str] = Field(
        default=None,
        description=(
            "The row's running balance as a decimal string when the statement "
            "prints one; null when it does not."
        ),
    )
    #: Row-level account label (combined statements); "" = statement account.
    account: str = Field(
        default="",
        description=(
            "On a combined multi-account statement, the heading of the "
            "section this row belongs to (e.g. \"EveryDay Checking - "
            "7077096985\"); blank on single-account statements."
        ),
    )
    #: §12.7v: the user's per-row category choice (review UI). "" = let the
    #: imports suggestions (merchant rules / sign fallback) decide.
    category: str = ""
    #: §12.7zo: the review-selected income source (row key → id). Null =
    #: unassigned; the commit validates the id against the sources table.
    source_id: Optional[int] = None
    #: §12.7zp: the row-level account re-link (Edit Selected dialog). Null =
    #: the group's binding applies; a set id wins over the request-level
    #: bind (the commit validates the id against the accounts table).
    account_id: Optional[int] = None
    #: §12.7zr: the row-level transfer-leg override (Edit Selected dialog).
    #: Null = the plan's auto-pair derivation applies.
    leg: Optional[Literal["outflow", "inflow", "transfer"]] = None
    #: §12.7zzz16: the row-level bucket override (the dialogs' Bucket
    #: select). Null = the derive stage's sign/kind derivation applies.
    bucket: Optional[Literal["deposit", "payment", "loan"]] = None

    @field_validator(
        "date", "description", "amount", "account", "category", mode="before"
    )
    @classmethod
    def _none_to_empty(cls, value: object) -> object:
        """Coerce a JSON null (or non-string cell) to the empty string."""
        return "" if value is None else value

    @field_validator("source_id", "account_id", mode="before")
    @classmethod
    def _none_to_none(cls, value: object) -> Optional[int]:
        """Coerce a JSON null (or absent key) to ``None``."""
        return None if value is None else int(str(value))


class BankStatementFields(BaseModel):
    """Canonical item: ONE bank statement extraction (§12.7zw).

    The LLM fills this shape — the field descriptions ARE the extraction
    contract (they ride ``model_json_schema()`` into the prompt); the
    per-kind prompt carries only the cross-cutting conventions. The rows
    are the transaction instances: a summary block, a section heading or a
    duplicate echo of an already-listed line is not a ``BankRow`` and is
    never emitted (see :class:`BankRow`).
    """

    model_config = ConfigDict(extra="ignore")

    account: str = Field(
        default="",
        description=(
            "The statement's account name. On a combined multi-account "
            "statement use a short combined label (e.g. \"Navy Federal "
            "Checking + Savings\"); on a single-account statement the "
            "account name. Prefer the statement's OWN account-identity line "
            "(an \"Account number: …\" line carrying the account or card "
            "number) over the cardholder/account-holder name; keep the "
            "digits in the label."
        ),
    )
    rows: List[BankRow] = Field(
        default_factory=list,
        description=(
            "The statement's TRANSACTION lines — one :class:`BankRow` per "
            "economic event. Skip balance-summary rows (Beginning Balance, "
            "Ending Balance, Totals, Statement Period — they feed "
            "``ending_balance`` instead) and any line that merely duplicates "
            "an already-listed line's date + amount (a detail echo, e.g. a "
            "bare \"ACH\" under a listed transfer). When in doubt, keep the "
            "row — the review grid shows it."
        ),
    )
    #: §12.7ze: the statement's ENDING balance from its summary block (BOA
    #: prints "Ending balance on January 6, 2026 $2,532.23" — the only
    #: balance signal on statements whose rows carry no running-balance
    #: column). Decimal string or null when the statement shows none.
    ending_balance: Optional[str] = Field(
        default=None,
        description=(
            "The summary block's ENDING balance as a decimal string (e.g. "
            "\"Ending balance on January 6, 2026 $2,532.23\" → \"2532.23\"); "
            "null when the statement shows none."
        ),
    )
    #: The statement's as-of date for the ending balance (ISO, e.g. the
    #: "January 6, 2026" it prints); null when absent — the commit then
    #: falls back to the last row date.
    ending_balance_date: Optional[str] = Field(
        default=None,
        description=(
            "The ISO date the ending balance belongs to (e.g. \"2026-01-06\"); "
            "null when absent."
        ),
    )
    #: §12.7zf: the statement's own product/type hint ("Adv Plus Banking",
    #: "EveryDay Checking", "Membership Savings") — the create-account
    #: form's kind suggestion for labels the deterministic parser cannot
    #: classify (digits-only BOA labels carry no kind keyword).
    account_type: Optional[str] = Field(
        default=None,
        description=(
            "The statement's own product/type words (e.g. \"Adv Plus "
            "Banking\", \"EveryDay Checking\", \"Membership Savings\"); null "
            "when absent."
        ),
    )

    @field_validator("account", "ending_balance", "ending_balance_date", "account_type", mode="before")
    @classmethod
    def _none_to_empty(cls, value: object) -> object:
        """Accept a cleared field sent as JSON null."""
        return "" if value is None else value

