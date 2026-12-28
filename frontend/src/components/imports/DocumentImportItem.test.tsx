import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { DocumentImportItem } from "@/components/imports/DocumentImportItem";
import { firstDataRow } from "@/test/grid";

import type { DocumentQueueItem } from "@/lib/importQueue";
import type {
  Account,
  AiCategorySuggestion,
  Category,
  DocumentKind,
  DocumentPreview,
  ImportProcessResult,
  IncomeSource,
  MortgageSuggestion,
  ProcessedRow,
} from "@/types";

vi.mock("@/lib/api", () => ({
  api: {
    get: vi.fn(),
    post: vi.fn(),
    put: vi.fn(),
    delete: vi.fn(),
    download: vi.fn(),
  },
  login: vi.fn(),
  logout: vi.fn(),
}));

const W2_FIELDS: Record<string, unknown> = {
  employer: "ACME ROBOTICS INC",
  ein: "12-3456789",
  tax_year: 2025,
  state: "GA",
  box1_wages: "85000.00",
  box2_federal_withheld: "12000.00",
  box3_ss_wages: "85000.00",
  box4_ss_tax: "5270.00",
  box5_medicare_wages: "85000.00",
  box6_medicare_tax: "1232.50",
  box16_state_wages: "85000.00",
  box17_state_tax: "3400.00",
};

function preview(overrides: Partial<DocumentPreview> = {}): DocumentPreview {
  return {
    kind: "w2",
    filename: "w2.pdf",
    source: "pdf-ocr",
    page_count: 1,
    duplicate: false,
    duplicate_of: null,
    warnings: [],
    fields: {},
    ocr_confidence: 91.5,
    ...overrides,
  };
}

function documentItem(
  overrides: Partial<DocumentQueueItem> = {},
): DocumentQueueItem {
  return {
    key: "w2.pdf|100|1000",
    path: "documents/w2.pdf",
    size: 100,
    lastModified: 1000,
    status: "review",
    error: null,
    pipeline: "document",
    kind: "w2",
    preview: null,
    editedFields: {},
    accountSelections: {},
    accountDrafts: {},
    rowCategoryOverrides: {},
    processed: null,
    duplicateInfo: null,
    tinRevealed: false,
    commitResult: null,
    seedBusy: false,
    ...overrides,
  };
}

/** §12.7zzz3: a bank statement's processed plan fixture — the Commit gate
 *  renders the commit button ONLY on the processed table, so the S1
 *  commit-label tests carry it. */
function bankProcessedFixture(
  rows: Partial<ProcessedRow>[] = [{}],
): ImportProcessResult {
  return {
    rows: rows.map((row, index) => ({
      line: index + 2,
      date: "2026-01-05",
      description: "COFFEE SHOP",
      amount: "-4.50",
      category: "Food & Dining",
      category_source: "bank",
      bucket: "payment",
      account_id: null,
      account: null,
      source_id: null,
      leg: null,
      leg_partner_line: null,
      duplicate: false,
      errors: [],
      ...row,
    })),
    importable: rows.length,
    duplicates: 0,
    transfers_created: 0,
    warnings: [],
  };
}

/** A full Account fixture with per-test overrides (S1 binding tests). */
function accountFixture(overrides: Partial<Account> = {}): Account {
  return {
    id: 1,
    institution: "Navy Federal",
    kind: "checking",
    account_number: "7077096985",
    label: "NFCU EveryDay Checking",
    is_asset: true,
    interest_rate_percent: null,
    lender: "",
    loan_number: "",
    notes: "",
    transaction_count: 0,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    ...overrides,
  };
}

interface ItemHandlers {
  onChangeKind: (kind: DocumentKind) => void;
  onRetry: () => void;
  onRemove: () => void;
  onEditedFieldChange: (key: string, value: string) => void;
  onToggleTin: () => void;
  onCommit: () => void;
  onSeedSchedule?: (suggestion: MortgageSuggestion) => void;
}

function renderReviewed(
  previewOverrides: Partial<DocumentPreview> = {},
  extra: Partial<DocumentQueueItem> = {},
  handlers: Partial<ItemHandlers> = {},
) {
  const allHandlers: ItemHandlers = {
    onChangeKind: vi.fn(),
    onRetry: vi.fn(),
    onRemove: vi.fn(),
    onEditedFieldChange: vi.fn(),
    onToggleTin: vi.fn(),
    onCommit: vi.fn(),
    ...handlers,
  };
  const base = documentItem({
    preview: preview({ fields: W2_FIELDS, ...previewOverrides }),
    editedFields: {
      employer: "ACME ROBOTICS INC",
      ein: "12-3456789",
      tax_year: "2025",
      state: "GA",
      box1_wages: "85000.00",
      box2_federal_withheld: "12000.00",
      box3_ss_wages: "85000.00",
      box4_ss_tax: "5270.00",
      box5_medicare_wages: "85000.00",
      box6_medicare_tax: "1232.50",
      box16_state_wages: "85000.00",
      box17_state_tax: "3400.00",
    },
    ...extra,
  });
  render(
    <DocumentImportItem
      item={base}
      {...allHandlers}
    />,
  );
  return { handlers: allHandlers, item: base };
}

beforeEach(() => {
  vi.clearAllMocks();
});

describe("DocumentImportItem — editable fields (§11.5a/§11.5b port)", () => {
  it("renders the preview fields as an editable form", () => {
    renderReviewed();
    expect(screen.getByLabelText("Employer")).toHaveValue("ACME ROBOTICS INC");
    expect(screen.getByLabelText("Box 1 Wages")).toHaveValue("85000.00");
    expect(screen.getByLabelText("Tax year")).toHaveValue("2025");
  });

  it("routes field edits through onEditedFieldChange", () => {
    const { handlers } = renderReviewed();
    fireEvent.change(screen.getByLabelText("Employer"), {
      target: { value: "ACME CORP" },
    });
    expect(handlers.onEditedFieldChange).toHaveBeenCalledWith(
      "employer",
      "ACME CORP",
    );
  });

  it("posts the commit through the parent when the fields are valid", () => {
    const { handlers } = renderReviewed();
    fireEvent.click(screen.getByRole("button", { name: /^Commit$/i }));
    expect(handlers.onCommit).toHaveBeenCalledTimes(1);
  });

  it("blocks commit and shows an inline error when a whole-number field is invalid", () => {
    const { handlers } = renderReviewed({}, {
      editedFields: {
        employer: "ACME ROBOTICS INC",
        ein: "12-3456789",
        tax_year: "20x25",
        state: "GA",
        box1_wages: "85000.00",
        box2_federal_withheld: "12000.00",
        box3_ss_wages: "85000.00",
        box4_ss_tax: "5270.00",
        box5_medicare_wages: "85000.00",
        box6_medicare_tax: "1232.50",
        box16_state_wages: "85000.00",
        box17_state_tax: "3400.00",
      },
    });
    const commit = screen.getByRole("button", { name: /^Commit$/i });
    expect(commit).toBeDisabled();
    expect(
      screen.getByText(/One or more values are not valid/),
    ).toBeInTheDocument();
    fireEvent.click(commit);
    expect(handlers.onCommit).not.toHaveBeenCalled();
  });

  it("masks the EIN and reveals it on toggle", () => {
    renderReviewed();
    const tinInput = screen.queryByLabelText("EIN");
    expect(tinInput).toBeNull(); // the EIN renders masked, not as an input
    expect(screen.getByText("••••••6789")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Reveal EIN" }),
    ).toBeInTheDocument();
  });

  it("routes the TIN toggle through onToggleTin", () => {
    const { handlers } = renderReviewed();
    fireEvent.click(screen.getByRole("button", { name: "Reveal EIN" }));
    expect(handlers.onToggleTin).toHaveBeenCalledTimes(1);
  });

  it("shows the raw EIN when the item is revealed", () => {
    renderReviewed({}, { tinRevealed: true });
    expect(screen.getByText("12-3456789")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Hide EIN" })).toBeInTheDocument();
  });
});

describe("DocumentImportItem — warnings and review badges", () => {
  it("renders every preview warning with unique keys", () => {
    renderReviewed({
      warnings: ["Low confidence OCR page.", "Low confidence OCR page."],
    });
    expect(screen.getByText("Preview warnings")).toBeInTheDocument();
    expect(screen.getAllByText("Low confidence OCR page.")).toHaveLength(2);
  });

  it("hides the warnings alert when the preview has none", () => {
    renderReviewed({ warnings: [] });
    expect(screen.queryByText("Preview warnings")).not.toBeInTheDocument();
  });

  it("shows the duplicate badge with the duplicate_of hint", () => {
    renderReviewed({ duplicate: true, duplicate_of: "w2-2024.pdf" });
    expect(
      screen.getByText('Matches previously imported "w2-2024.pdf"'),
    ).toBeInTheDocument();
  });

  it("asks about the duplicate document BEFORE the extraction (§12.7zxc)", () => {
    const keep = vi.fn();
    const discard = vi.fn();
    render(
      <DocumentImportItem
        item={documentItem({
          status: "checking",
          preview: null,
          duplicateInfo: {
            kind: "w2",
            fingerprint: "abc",
            page_count: 1,
            duplicate: true,
            duplicate_of: "w2-2024.pdf",
          },
        })}
        onChangeKind={vi.fn()}
        onRetry={vi.fn()}
        onRemove={vi.fn()}
        onEditedFieldChange={vi.fn()}
        onToggleTin={vi.fn()}
        onCommit={vi.fn()}
        onKeepDuplicate={keep}
        onDiscardDuplicate={discard}
      />,
    );
    expect(screen.getByText("Duplicate document")).toBeInTheDocument();
    expect(
      screen.getByText(/Extract anyway\?/),
    ).toBeInTheDocument();
    // The ask names the prior import and fires BEFORE the preview (the
    // extraction has not run — the item carries no preview).
    expect(
      screen.getByText(/matches previously imported "w2-2024.pdf"/),
    ).toBeInTheDocument();
    // "Keep & extract" routes the keep answer to the parent (the
    // extraction starts); "Discard" drops the item — neither ever renders
    // the review body (the item stays in ``checking`` until the parent
    // re-runs the pipeline).
    fireEvent.click(screen.getByRole("button", { name: /Keep & extract/ }));
    expect(keep).toHaveBeenCalledTimes(1);
    fireEvent.click(
      screen.getByRole("button", { name: /Discard/ }),
    );
    expect(discard).toHaveBeenCalledTimes(1);
  });

  it("Keep & extract hands the extraction to the parent (§12.7zxc)", () => {
    const keep = vi.fn();
    const discard = vi.fn();
    render(
      <DocumentImportItem
        item={documentItem({
          status: "checking",
          preview: null,
          duplicateInfo: {
            kind: "w2",
            fingerprint: "abc",
            page_count: 1,
            duplicate: true,
            duplicate_of: null,
          },
        })}
        onChangeKind={vi.fn()}
        onRetry={vi.fn()}
        onRemove={vi.fn()}
        onEditedFieldChange={vi.fn()}
        onToggleTin={vi.fn()}
        onCommit={vi.fn()}
        onKeepDuplicate={keep}
        onDiscardDuplicate={discard}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: /Keep & extract/ }));
    expect(keep).toHaveBeenCalledTimes(1);
    // A keep with no filename still names the prior import generically.
    expect(screen.getByText(/matches previously imported file/)).toBeInTheDocument();
    expect(discard).not.toHaveBeenCalled();
  });

  it("shows the OCR confidence line and badge", () => {
    renderReviewed({ source: "pdf-ocr", ocr_confidence: 72.5 });
    expect(
      screen.getByText("OCR confidence: 72.5%"),
    ).toBeInTheDocument();
    expect(screen.getByText("OCR confidence 72.5%")).toBeInTheDocument();
  });

  it("offers the kind selector with the four document kinds", () => {
    renderReviewed();
    const trigger = screen.getByRole("combobox", { name: /document type/i });
    fireEvent.click(trigger);
    for (const label of [
      "W-2",
      "1099-INT/DIV",
      "Mortgage statement",
      "Bank statement",
    ]) {
      // The trigger renders the current kind ("W-2") beside the option list,
      // so match the option nodes specifically.
      expect(
        screen.getAllByText(label).length,
      ).toBeGreaterThanOrEqual(1);
    }
    expect(screen.getAllByText("1099-INT/DIV").length).toBeGreaterThanOrEqual(1);
  });

  it("routes a kind change through onChangeKind", () => {
    const { handlers } = renderReviewed();
    fireEvent.click(screen.getByRole("combobox", { name: /document type/i }));
    fireEvent.click(screen.getByText("Mortgage statement"));
    expect(handlers.onChangeKind).toHaveBeenCalledWith("mortgage");
  });
});

describe("DocumentImportItem — bank statement rows", () => {
  const BANK_PREVIEW = preview({
    kind: "bank_statement",
    fields: {
      account: "Checking ····1234",
      rows: [
        {
          date: "2026-01-05",
          description: "COFFEE SHOP",
          amount: "-4.50",
          account: "EveryDay Checking - 7077096985",
        },
        { date: "2026-01-06", description: "PAYROLL", amount: "3200.00" },
      ],
      rows_status: [{ duplicate: false, errors: [] }, { duplicate: true, errors: [] }],
    },
  });

  it("renders the rows grid with the account field and per-row accounts", async () => {
    renderReviewed(BANK_PREVIEW, {
      kind: "bank_statement",
      editedFields: { account: "Checking ····1234" },
    });
    expect(screen.getByLabelText("Account")).toHaveValue("Checking ····1234");
    // AG Grid rows render asynchronously. The first row keeps its own
    // account label; the second falls back to the statement account.
    expect(await screen.findByText("COFFEE SHOP")).toBeInTheDocument();
    expect(
      await screen.findByText("EveryDay Checking - 7077096985"),
    ).toBeInTheDocument();
    expect(await screen.findByText("Duplicate")).toBeInTheDocument();
  });
});

describe("DocumentImportItem — lifecycle states", () => {
  function renderWithItem(item: DocumentQueueItem) {
    const handlers: ItemHandlers = {
      onChangeKind: vi.fn(),
      onRetry: vi.fn(),
      onRemove: vi.fn(),
      onEditedFieldChange: vi.fn(),
      onToggleTin: vi.fn(),
      onCommit: vi.fn(),
    };
    render(<DocumentImportItem item={item} {...handlers} />);
    return handlers;
  }

  it("shows the extracting state while previewing", () => {
    renderWithItem(documentItem({ status: "previewing" }));
    expect(screen.getByRole("status")).toBeInTheDocument();
    expect(screen.getByText("Extracting…")).toBeInTheDocument();
  });

  it("shows the checking state while the duplicate check runs (§12.7zxc)", () => {
    renderWithItem(documentItem({ status: "checking", preview: null }));
    expect(screen.getByRole("status")).toBeInTheDocument();
    expect(screen.getByText("Checking for duplicates…")).toBeInTheDocument();
  });

  it("shows the error alert with Retry on a failed preview", () => {
    const handlers = renderWithItem(
      documentItem({ status: "error", error: "Extraction failed: LLM down." }),
    );
    expect(screen.getByText("Preview failed")).toBeInTheDocument();
    expect(
      screen.getByText("Extraction failed: LLM down."),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /^Retry$/i }));
    expect(handlers.onRetry).toHaveBeenCalledTimes(1);
  });

  it("shows the committed summary with document and batch ids", () => {
    renderReviewed({}, {
      status: "committed",
      commitResult: {
        status: "committed",
        document_id: 7,
        imported: 2,
        skipped_duplicates: 1,
        batch_id: 3,
        batch_ids: [3],
        warnings: [],
      },
    });
    expect(
      screen.getByText((content) =>
        content.startsWith("Saved to tax documents."),
      ),
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        (content) => content.includes("(document #7 · batch #3)"),
      ),
    ).toBeInTheDocument();
    // The commit button is gone once committed.
    expect(
      screen.queryByRole("button", { name: /^Commit$/i }),
    ).not.toBeInTheDocument();
  });

  it("lists every import batch for a combined multi-account commit", () => {
    renderReviewed(
      { kind: "bank_statement", fields: { account: "Navy Federal Checking" } },
      {
        kind: "bank_statement",
        status: "committed",
        commitResult: {
        status: "committed",
        document_id: null,
        imported: 16,
        skipped_duplicates: 0,
        batch_id: 3,
        batch_ids: [3, 4],
        warnings: [],
      },
    });
    expect(
      screen.getByText((content) =>
        content.includes("Imported 16 transaction(s)."),
      ),
    ).toBeInTheDocument();
    // Two accounts → two batches, named in the summary.
    expect(screen.queryByText(/batches #3, #4/)).not.toBeNull();
  });

  it("shows the confirmation panel with bound accounts for a bank commit", () => {
    renderReviewed(
      {
        kind: "bank_statement",
        fields: { account: "Navy Federal Checking" },
      },
      {
        kind: "bank_statement",
        status: "committed",
        commitResult: {
          status: "committed",
          document_id: null,
          imported: 16,
          skipped_duplicates: 0,
          batch_id: 3,
          batch_ids: [3],
          bound_accounts: [
            {
              label: "EveryDay Checking - 7077096985",
              account: accountFixture({
                id: 5,
                institution: "EveryDay",
                kind: "checking",
                account_number: "7077096985",
                label: "EveryDay Checking",
              }),
            },
          ],
          warnings: [],
        },
      },
    );
    expect(
      screen.getByText((content) =>
        content.startsWith("Imported 16 transaction(s)."),
      ),
    ).toBeInTheDocument();
    expect(
      screen.getByText((content) =>
        content.startsWith("Account binding confirmed"),
      ),
    ).toBeInTheDocument();
    expect(
      screen.getByText("EveryDay Checking - 7077096985"),
    ).toBeInTheDocument();
    expect(screen.getByText("EveryDay Checking (7077096985)")).toBeInTheDocument();
  });

  it("flags auto-created accounts in the confirmation panel", () => {
    renderReviewed(
      {
        kind: "bank_statement",
        fields: { account: "Navy Federal Checking" },
      },
      {
        kind: "bank_statement",
        status: "committed",
        commitResult: {
          status: "committed",
          document_id: null,
          imported: 2,
          skipped_duplicates: 0,
          batch_id: 3,
          batch_ids: [3],
          bound_accounts: [
            {
              label: "Membership Savings - 3097190072",
              account: accountFixture({
                id: 6,
                institution: "Membership",
                kind: "savings",
                account_number: "3097190072",
                label: "Membership Savings - 3097190072",
              }),
            },
          ],
          warnings: [
            "Auto-created account 'Membership Savings - 3097190072' from the statement label.",
          ],
        },
      },
    );
    expect(screen.getByText("Auto-created")).toBeInTheDocument();
    expect(
      screen.getByText(/review and rename them any time in Banking settings/),
    ).toBeInTheDocument();
  });

  it("removes the item via onRemove", () => {
    const { handlers } = renderReviewed();
    fireEvent.click(screen.getByRole("button", { name: /Remove/i }));
    expect(handlers.onRemove).toHaveBeenCalledTimes(1);
  });

  it("offers the one-step schedule seed for a mortgage commit (§12.7f)", () => {
    const suggestion: MortgageSuggestion = {
      kind: "payment",
      description: "PIEDMONT MORTGAGE mortgage",
      category: "Mortgage",
      amount: "1850.00",
      start_date: "2026-11-15",
      duration_months: 225,
      cadence: "monthly",
      notes: "Auto-filled from the 2026-11-01 mortgage statement.",
    };
    const onSeedSchedule = vi.fn();
    renderReviewed(
      { kind: "mortgage" },
      {
        kind: "mortgage",
        status: "committed",
        commitResult: {
          status: "committed",
          document_id: 7,
          imported: 0,
          skipped_duplicates: 0,
          batch_id: null,
          batch_ids: [],
          schedule_suggestion: suggestion,
          warnings: [],
        },
      },
      { onSeedSchedule },
    );

    expect(
      screen.getByText((content) =>
        content.startsWith("Saved mortgage statement."),
      ),
    ).toBeInTheDocument();
    // The horizon is surfaced in the offer copy.
    expect(screen.getByText(/225 months to payoff/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Seed monthly schedule/i }));
    expect(onSeedSchedule).toHaveBeenCalledWith(suggestion);
  });

  it("keeps the plain summary when the mortgage commit has no suggestion", () => {
    renderReviewed(
      { kind: "mortgage" },
      {
        kind: "mortgage",
        status: "committed",
        commitResult: {
          status: "committed",
          document_id: 8,
          imported: 0,
          skipped_duplicates: 0,
          batch_id: null,
          batch_ids: [],
          schedule_suggestion: null,
          warnings: [],
        },
      },
    );
    expect(
      screen.getByText((content) =>
        content.startsWith("Saved mortgage statement."),
      ),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /Seed monthly schedule/i }),
    ).not.toBeInTheDocument();
  });
});

describe("DocumentImportItem — mortgage payment history", () => {
  const MORTGAGE_HISTORY_FIELDS: Record<string, unknown> = {
    lender: "PIEDMONT MORTGAGE",
    loan_number: "PM-99001",
    statement_date: "2026-11-01",
    due_day: 1,
    total_payment: "1850.00",
    principal: "900.00",
    interest: "650.00",
    escrow: "300.00",
    remaining_balance: "240000.00",
    interest_rate_percent: "6.5000",
    payment_history: [
      {
        payment_date: "2026-10-01",
        principal: "1200.00",
        interest: "250.00",
        escrow: "300.00",
        total: "1500.00",
        ytd_interest: "6100.00",
      },
      {
        payment_date: "2026-11-01",
        principal: "1201.00",
        interest: "251.00",
        escrow: "300.00",
        total: "1501.00",
        ytd_interest: "6750.00",
      },
    ],
  };

  it("renders the read-only payment-history table below the edit form", () => {
    renderReviewed(
      { kind: "mortgage", fields: MORTGAGE_HISTORY_FIELDS },
      {
        kind: "mortgage",
        editedFields: { lender: "PIEDMONT MORTGAGE" },
      },
    );
    expect(screen.getByText("Past payment breakdown")).toBeInTheDocument();
    // Bare ISO dates render via formatDate (pinned to local midnight).
    expect(screen.getByText("Oct 01, 2026")).toBeInTheDocument();
    expect(screen.getByText("Nov 01, 2026")).toBeInTheDocument();
    // Money formats via formatMoney at display time — including the
    // last-month Interest leg and the YTD interest (§12.7zvw).
    expect(screen.getByText("$1,200.00")).toBeInTheDocument();
    expect(screen.getByText("$251.00")).toBeInTheDocument();
    expect(screen.getByText("$1,500.00")).toBeInTheDocument();
    expect(screen.getByText("$6,750.00")).toBeInTheDocument();
    // The edit form still renders alongside.
    expect(screen.getByLabelText("Lender")).toHaveValue("PIEDMONT MORTGAGE");
  });

  it("renders no table when the statement carries no payment history", () => {
    const { payment_history: _history, ...withoutHistory } =
      MORTGAGE_HISTORY_FIELDS;
    renderReviewed(
      { kind: "mortgage", fields: withoutHistory },
      { kind: "mortgage" },
    );
    expect(screen.queryByText("Past payment breakdown")).not.toBeInTheDocument();
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
  });
});

describe("DocumentImportItem — AI category suggestions (§12.7zv)", () => {
  function bankPreviewWithRows(): DocumentPreview {
    return preview({
      kind: "bank_statement",
      fields: {
        account: "Navy Federal Checking",
        rows: [
          {
            date: "2026-01-05",
            description: "COFFEE SHOP",
            amount: "-4.50",
          },
        ],
        rows_status: [{ duplicate: false, errors: [] }],
      },
    });
  }

  function renderBankItemWithSuggestions(
    props: Partial<React.ComponentProps<typeof DocumentImportItem>> = {},
  ) {
    const item = documentItem({
      kind: "bank_statement",
      preview: bankPreviewWithRows(),
      editedFields: { account: "Navy Federal Checking" },
    });
    render(
      <DocumentImportItem
        item={item}
        onChangeKind={vi.fn()}
        onRetry={vi.fn()}
        onRemove={vi.fn()}
        onEditedFieldChange={vi.fn()}
        onToggleTin={vi.fn()}
        onCommit={vi.fn()}
        {...props}
      />,
    );
    return item;
  }

  it("renders no AI card pre-process (the ask folded into processing)", () => {
    renderBankItemWithSuggestions();
    expect(
      screen.queryByText("AI category suggestions"),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Ask the AI" }),
    ).not.toBeInTheDocument();
  });
});

describe("DocumentImportItem — bank statement account binding (S1)", () => {
  const CATEGORIES: Category[] = [
    {
      id: 1,
      name: "Food & Dining",
      description: "Groceries, restaurants",
      is_income: false,
      parent_category: null,
      usage_count: 0,
    },
    {
      id: 2,
      name: "Entertainment",
      description: "Movies, hobbies, subscriptions",
      is_income: false,
      parent_category: null,
      usage_count: 0,
    },
  ];

  const ACCOUNT = accountFixture({
    id: 11,
    institution: "Navy Federal",
    kind: "checking",
    account_number: "7077096985",
    label: "NFCU EveryDay Checking",
  });

  /** §12.7zo: the income sources for the rows grid's Source column. */
  const SOURCES: IncomeSource[] = [
    {
      id: 7,
      name: "ACME ROBOTICS",
      kind: "w2_employer",
      notes: "",
      created_at: "2026-01-01T00:00:00",
      updated_at: "2026-01-01T00:00:00",
    },
  ];

  /** A second account the tests bind against (the matched ACCOUNT id is the
   *  preview's pre-selection, so choosing IT fires no onValueChange). */
  const OTHER_ACCOUNT = accountFixture({
    id: 12,
    institution: "Capital One",
    kind: "credit_card",
    account_number: "9999",
    label: "Capital One Quicksilver",
  });

  function bankPreviewWithLabels(): DocumentPreview {
    return preview({
      kind: "bank_statement",
      fields: {
        account: "Navy Federal Checking",
        rows: [
          {
            date: "2026-01-05",
            description: "COFFEE SHOP",
            amount: "-4.50",
            account: "EveryDay Checking - 7077096985",
          },
        ],
        rows_status: [{ duplicate: false, errors: [] }],
      },
      account_labels: ["EveryDay Checking - 7077096985"],
      account_matches: [ACCOUNT],
    });
  }

  function renderBankItem(
    extra: Partial<DocumentQueueItem> = {},
    props: Partial<React.ComponentProps<typeof DocumentImportItem>> = {},
  ) {
    const handlers: ItemHandlers = {
      onChangeKind: vi.fn(),
      onRetry: vi.fn(),
      onRemove: vi.fn(),
      onEditedFieldChange: vi.fn(),
      onToggleTin: vi.fn(),
      onCommit: vi.fn(),
    };
    const item = documentItem({
      kind: "bank_statement",
      preview: bankPreviewWithLabels(),
      editedFields: { account: "Navy Federal Checking" },
      accountSelections: {},
      ...extra,
    });
    render(
      <DocumentImportItem
        item={item}
        accounts={[ACCOUNT, OTHER_ACCOUNT]}
        onAccountSelectionChange={vi.fn()}
        {...handlers}
        {...props}
      />,
    );
    return { item, handlers };
  }

  it("renders one bind Select per account label", () => {
    renderBankItem();
    // One Select per label: "Leave unbound" + the existing accounts, with
    // a "New account…" button beside it.
    expect(
      screen.getByLabelText("Bind EveryDay Checking - 7077096985 to an account"),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "New account…" }),
    ).toBeInTheDocument();
  });

  it("shows the Binding-to caption when a label matches an account", () => {
    renderBankItem();
    // The preview's match pre-selects the account, so the caption names it.
    expect(screen.getByText(/Binding to NFCU EveryDay Checking/)).toBeInTheDocument();
  });

  it("shows the Matched confirmation badge when a label matches an account", () => {
    renderBankItem();
    // §12.7zxg: the possible match is surfaced as an explicit confirm
    // affordance — a "Matched" badge naming the pre-selected account —
    // above the bind Select.
    expect(screen.getByText("Matched")).toBeInTheDocument();
    expect(
      screen.getByText(/EveryDay Checking - 7077096985 →/),
    ).toBeInTheDocument();
    // The matched account name rides the caption (and the Select's
    // selected value) — at least one occurrence.
    expect(
      screen.getAllByText(/NFCU EveryDay Checking/).length,
    ).toBeGreaterThan(0);
  });

  it("hides the Matched confirmation badge when no label matches", () => {
    const item = documentItem({
      kind: "bank_statement",
      preview: {
        ...bankPreviewWithLabels(),
        account_matches: [null],
      },
      editedFields: { account: "Navy Federal Checking" },
      accountSelections: {},
    });
    render(
      <DocumentImportItem
        item={item}
        accounts={[ACCOUNT, OTHER_ACCOUNT]}
        onAccountSelectionChange={vi.fn()}
        onChangeKind={vi.fn()}
        onRetry={vi.fn()}
        onRemove={vi.fn()}
        onEditedFieldChange={vi.fn()}
        onToggleTin={vi.fn()}
        onCommit={vi.fn()}
      />,
    );
    expect(screen.queryByText("Matched")).not.toBeInTheDocument();
  });

  it("routes the Leave unbound Select item through onAccountSelectionChange", () => {
    const onAccountSelectionChange = vi.fn();
    renderBankItem({}, { onAccountSelectionChange });
    const select = screen.getByLabelText(
      "Bind EveryDay Checking - 7077096985 to an account",
    );
    fireEvent.click(select);
    fireEvent.click(screen.getByRole("option", { name: "Leave unbound" }));
    expect(onAccountSelectionChange).toHaveBeenCalledWith(
      "EveryDay Checking - 7077096985",
      null,
    );
  });

  it("routes an existing-account Select choice through onAccountSelectionChange", () => {
    const onAccountSelectionChange = vi.fn();
    renderBankItem({}, { onAccountSelectionChange });
    const select = screen.getByLabelText(
      "Bind EveryDay Checking - 7077096985 to an account",
    );
    fireEvent.click(select);
    // The matched account is the current selection (no onValueChange); pick
    // the OTHER account so the choice actually fires.
    fireEvent.click(
      screen.getByRole("option", {
        name: "Capital One Quicksilver (9999)",
      }),
    );
    expect(onAccountSelectionChange).toHaveBeenCalledWith(
      "EveryDay Checking - 7077096985",
      12,
    );
  });

  it("hides the binding block when the parent passes no selection handler", () => {
    renderBankItem({}, { onAccountSelectionChange: undefined });
    expect(
      screen.queryByLabelText(
        "Bind EveryDay Checking - 7077096985 to an account",
      ),
    ).toBeNull();
  });

  it("opens the create form pre-filled from the parsed label", () => {
    const onAccountDraftChange = vi.fn();
    renderBankItem({}, { onAccountDraftChange });
    fireEvent.click(screen.getByRole("button", { name: "New account…" }));
    expect(onAccountDraftChange).toHaveBeenCalledWith(
      "EveryDay Checking - 7077096985",
      {
        open: true,
        draft: {
          institution: "EveryDay",
          kind: "checking",
          account_number: "7077096985",
          label: "EveryDay Checking - 7077096985",
          display_name: "",
        },
      },
    );
  });

  it("§12.7zf: the preview's suggested kind pre-fills the create form", () => {
    // A digits-only BOA label ("3340 2895 5110") carries no kind keyword —
    // the parser defaults to "checking"; the preview's suggestion (from the
    // statement's own "Adv Plus Banking" words) must win.
    const digitsOnly = preview({
      kind: "bank_statement",
      fields: {
        account: "Account Number: 3340 2895 5110",
        rows: [
          {
            date: "2026-01-02",
            description: "Zelle payment from RENT",
            amount: "2000.00",
          },
        ],
        rows_status: [{ duplicate: false, errors: [] }],
        ending_balance: "2532.23",
        ending_balance_date: "2026-01-06",
      },
      account_labels: ["Account Number: 3340 2895 5110"],
      account_matches: [null],
      suggested_kinds: ["checking"],
    });
    const onAccountDraftChange = vi.fn();
    const item = documentItem({
      kind: "bank_statement",
      preview: digitsOnly,
      editedFields: { account: "Account Number: 3340 2895 5110" },
      accountSelections: {},
    });
    render(
      <DocumentImportItem
        item={item}
        accounts={[]}
        onAccountSelectionChange={vi.fn()}
        onChangeKind={vi.fn()}
        onRetry={vi.fn()}
        onRemove={vi.fn()}
        onEditedFieldChange={vi.fn()}
        onToggleTin={vi.fn()}
        onCommit={vi.fn()}
        onAccountDraftChange={onAccountDraftChange}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "New account…" }));
    expect(onAccountDraftChange).toHaveBeenCalledWith(
      "Account Number: 3340 2895 5110",
      {
        open: true,
        draft: expect.objectContaining({
          kind: "checking",
          account_number: "334028955110",
          label: "Account Number: 3340 2895 5110",
        }),
      },
    );
    // A null suggestion keeps the parser's default (no false guess) —
    // rendered in isolation so the assertion is unambiguous.
    const nullSuggestion = {
      ...digitsOnly,
      suggested_kinds: [null],
    };
    const second = documentItem({
      kind: "bank_statement",
      preview: nullSuggestion,
      editedFields: { account: "Account Number: 3340 2895 5110" },
      accountSelections: {},
    });
    // Isolate the second render so its button is the only one in the DOM.
    cleanup();
    const onSecondDraftChange = vi.fn();
    render(
      <DocumentImportItem
        item={second}
        accounts={[]}
        onAccountSelectionChange={vi.fn()}
        onChangeKind={vi.fn()}
        onRetry={vi.fn()}
        onRemove={vi.fn()}
        onEditedFieldChange={vi.fn()}
        onToggleTin={vi.fn()}
        onCommit={vi.fn()}
        onAccountDraftChange={onSecondDraftChange}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "New account…" }));
    // No suggestion, no keyword → the parser's own default (no false guess).
    expect(onSecondDraftChange).toHaveBeenCalledWith(
      "Account Number: 3340 2895 5110",
      {
        open: true,
        draft: expect.objectContaining({ kind: "other" }),
      },
    );
  });

  it("shows the create form while a draft entry is open", () => {
    renderBankItem(
      {
        accountDrafts: {
          "EveryDay Checking - 7077096985": {
            open: true,
            draft: {
              institution: "EveryDay",
              kind: "checking",
              account_number: "7077096985",
              label: "EveryDay Checking - 7077096985",
              display_name: "My Checking",
            },
          },
        },
      },
      { onAccountDraftChange: vi.fn() },
    );
    expect(screen.getByLabelText("Institution")).toHaveValue("EveryDay");
    expect(screen.getByLabelText("Account Name")).toHaveValue("My Checking");
  });

  it("Edit on a saved draft reopens the form from the parser (entry drops)", () => {
    const onAccountDraftChange = vi.fn();
    const saved = {
      institution: "EveryDay",
      kind: "checking" as const,
      account_number: "7077096985",
      label: "EveryDay Checking - 7077096985",
      display_name: "My Checking",
    };
    renderBankItem(
      {
        accountDrafts: {
          "EveryDay Checking - 7077096985": { open: false, draft: saved },
        },
      },
      { onAccountDraftChange },
    );
    // The row-end Edit button shares the accessible name; the draft's Edit
    // is the outline variant (the row-end one is destructive red).
    const draftEdit = screen
      .getAllByRole("button", { name: "Edit" })
      .find((button) => button.className.includes("border")) as HTMLElement;
    fireEvent.click(draftEdit);
    expect(onAccountDraftChange).toHaveBeenCalledWith(
      "EveryDay Checking - 7077096985",
      {
        open: true,
        draft: {
          institution: "EveryDay",
          kind: "checking",
          account_number: "7077096985",
          label: "EveryDay Checking - 7077096985",
          display_name: "",
        },
      },
    );
  });

  it("Cancel on a fresh form removes the entry (back to the buttons)", () => {
    const onAccountDraftChange = vi.fn();
    renderBankItem(
      {
        accountDrafts: {
          "EveryDay Checking - 7077096985": {
            open: true,
            draft: {
              institution: "EveryDay",
              kind: "checking",
              account_number: "7077096985",
              label: "EveryDay Checking - 7077096985",
              display_name: "",
            },
          },
        },
      },
      { onAccountDraftChange },
    );
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(onAccountDraftChange).toHaveBeenCalledWith(
      "EveryDay Checking - 7077096985",
      undefined,
    );
  });

  it("edits the open form through onAccountDraftChange", () => {
    const onAccountDraftChange = vi.fn();
    renderBankItem(
      {
        accountDrafts: {
          "EveryDay Checking - 7077096985": {
            open: true,
            draft: {
              institution: "EveryDay",
              kind: "checking",
              account_number: "7077096985",
              label: "EveryDay Checking - 7077096985",
              display_name: "",
            },
          },
        },
      },
      { onAccountDraftChange },
    );
    fireEvent.change(screen.getByLabelText("Account Name"), {
      target: { value: "Capital One" },
    });
    expect(onAccountDraftChange).toHaveBeenCalledWith(
      "EveryDay Checking - 7077096985",
      expect.objectContaining({
        open: true,
        draft: expect.objectContaining({ display_name: "Capital One" }),
      }),
    );
  });

  it("Save draft hides the form behind the Edit button; the card commits", () => {
    const onAccountDraftChange = vi.fn();
    const onCommit = vi.fn();
    const saved = {
      institution: "EveryDay",
      kind: "checking" as const,
      account_number: "7077096985",
      label: "EveryDay Checking - 7077096985",
      display_name: "My Checking",
    };
    renderBankItem(
      {
        // §12.7zzz3: the Commit gate — the bank card's commit button
        // renders ONLY on the processed table.
        processed: bankProcessedFixture(),
        accountDrafts: {
          "EveryDay Checking - 7077096985": { open: false, draft: saved },
        },
      },
      { onAccountDraftChange, onCommit },
    );
    // A saved draft shows the bound-name caption + Edit, not the form.
    expect(screen.getByText(/New account:/)).toBeInTheDocument();
    expect(
      screen.getAllByRole("button", { name: "Edit" }).length,
    ).toBeGreaterThan(0);
    expect(screen.queryByLabelText("Institution")).toBeNull();
    // The card's contextual button says what the commit will do.
    expect(
      screen.getByRole("button", { name: "Create account & commit" }),
    ).toBeInTheDocument();
    fireEvent.click(
      screen.getByRole("button", { name: "Create account & commit" }),
    );
    expect(onCommit).toHaveBeenCalledTimes(1);
  });

  it("the form's Save draft stores the entry closed", () => {
    const onAccountDraftChange = vi.fn();
    const onCommit = vi.fn();
    renderBankItem(
      {
        accountDrafts: {
          "EveryDay Checking - 7077096985": {
            open: true,
            draft: {
              institution: "EveryDay",
              kind: "checking",
              account_number: "7077096985",
              label: "EveryDay Checking - 7077096985",
              display_name: "My Checking",
            },
          },
        },
      },
      { onAccountDraftChange, onCommit },
    );
    fireEvent.click(screen.getByRole("button", { name: "Save draft" }));
    expect(onAccountDraftChange).toHaveBeenCalledWith(
      "EveryDay Checking - 7077096985",
      {
        open: false,
        draft: expect.objectContaining({ display_name: "My Checking" }),
      },
    );
    expect(onCommit).not.toHaveBeenCalled();
  });

  it("Remove on a saved draft drops the entry (buttons return)", () => {
    const onAccountDraftChange = vi.fn();
    const saved = {
      institution: "EveryDay",
      kind: "checking" as const,
      account_number: "7077096985",
      label: "EveryDay Checking - 7077096985",
      display_name: "My Checking",
    };
    renderBankItem(
      {
        accountDrafts: {
          "EveryDay Checking - 7077096985": { open: false, draft: saved },
        },
      },
      { onAccountDraftChange },
    );
    fireEvent.click(
      screen.getByRole("button", {
        name: "Remove the new-account draft for EveryDay Checking - 7077096985",
      }),
    );
    expect(onAccountDraftChange).toHaveBeenCalledWith(
      "EveryDay Checking - 7077096985",
      undefined,
    );
  });

  it("the card's button stays plain Commit without a saved draft", () => {
    const onCommit = vi.fn();
    renderBankItem({ processed: bankProcessedFixture() }, { onCommit });
    expect(screen.getByRole("button", { name: "Commit" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Commit" }));
    expect(onCommit).toHaveBeenCalledTimes(1);
  });

  it("the staged bank table hides the commit button (§12.7zzz3)", () => {
    // The Commit gate: a bank statement's commit renders ONLY on the
    // processed table — the staged table shows the process button alone
    // (the handler-less render hides it; with onProcess wired the staged
    // table still shows no commit).
    renderBankItem({}, { onProcess: vi.fn() });
    expect(
      screen.getByRole("button", { name: "Send to Processing" }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Commit" })).toBeNull();
  });

  it("an open (unsaved) form does not change the Commit label", () => {
    const onCommit = vi.fn();
    renderBankItem(
      {
        processed: bankProcessedFixture(),
        accountDrafts: {
          "EveryDay Checking - 7077096985": {
            open: true,
            draft: {
              institution: "EveryDay",
              kind: "checking",
              account_number: "7077096985",
              label: "EveryDay Checking - 7077096985",
              display_name: "",
            },
          },
        },
      },
      { onCommit },
    );
    expect(screen.getByRole("button", { name: "Commit" })).toBeInTheDocument();
  });

  it("renders the Category dropdown cell in the rows grid (§12.7zn)", async () => {
    renderBankItem({}, { categories: CATEGORIES });
    await waitFor(
      () => {
        expect(screen.getByText("COFFEE SHOP")).toBeInTheDocument();
      },
      { timeout: 4000 },
    );
    // The Category column is an in-cell dropdown (cell index 4: 0 = the
    // selection checkbox, 1 = Date, 2 = Description, 3 = Account,
    // 4 = Amount → wait, Amount is 4; Category is 5). Clicking it opens
    // the editor.
    const dataRow = firstDataRow();
    const categoryCell = within(dataRow).getAllByRole("cell")[5] as HTMLElement;
    // §12.7zw-next: the double-click opens the in-place editor (the
    // per-cell pencil retired).
    fireEvent.doubleClick(categoryCell);
    expect(screen.getByLabelText("Edit Category")).toBeInTheDocument();
  });

  it("routes a category choice through onRowCategoryOverride (§12.7zn)", async () => {
    const onRowCategoryOverride = vi.fn();
    renderBankItem({}, { categories: CATEGORIES, onRowCategoryOverride });
    await waitFor(
      () => {
        expect(screen.getByText("COFFEE SHOP")).toBeInTheDocument();
      },
      { timeout: 4000 },
    );
    const dataRow = firstDataRow();
    const categoryCell = within(dataRow).getAllByRole("cell")[5] as HTMLElement;
    // §12.7zw-next: the double-click opens the in-place editor (the pencil
    // retired).
    fireEvent.doubleClick(categoryCell);
    fireEvent.click(screen.getByLabelText("Edit Category"));
    fireEvent.click(screen.getAllByText("Food & Dining").at(-1) as HTMLElement);
    expect(onRowCategoryOverride).toHaveBeenCalledWith(
      "2026-01-05|COFFEE SHOP",
      "Food & Dining",
    );
  });

  it("shows the saved per-row choice (§12.7v)", async () => {
    renderBankItem(
      {
        rowCategoryOverrides: { "2026-01-05|COFFEE SHOP": "Food & Dining" },
      },
      { categories: CATEGORIES },
    );
    await waitFor(
      () => {
        expect(screen.getByText("COFFEE SHOP")).toBeInTheDocument();
      },
      { timeout: 4000 },
    );
    // The override renders as the cell's displayed value.
    const dataRow = firstDataRow();
    const categoryCell = within(dataRow).getAllByRole("cell")[5] as HTMLElement;
    expect(categoryCell.textContent).toContain("Food & Dining");
  });

  it("renders the leg override in the Leg column (§12.7zxh)", async () => {
    // The row-end Edit dialog's leg choice rides the commit — the preview
    // grid must show it, not just the derived stamp (the reported "role
    // not reflected" bug). The preview's derived leg is null; the
    // override "outflow" wins the cell.
    renderBankItem({
      rowLegOverrides: { "2026-01-05|COFFEE SHOP": "outflow" },
    });
    await waitFor(
      () => {
        expect(screen.getByText("COFFEE SHOP")).toBeInTheDocument();
      },
      { timeout: 4000 },
    );
    const dataRow = firstDataRow();
    // Column order: 0 = checkbox, 1 = Date, 2 = Description, 3 = Account,
    // 4 = Amount, 5 = Category, 6 = Source, 7 = Bucket, 8 = Leg, 9 = Status.
    const legCell = within(dataRow).getAllByRole("cell")[8] as HTMLElement;
    expect(legCell.textContent).toContain("Paired");
  });

  it("renders Unpaired in the Leg column when the row has no leg", async () => {
    // The locked display rule: the Leg column says only "Paired" or
    // "Unpaired" — a row with no derived leg (and no override) renders
    // the Unpaired badge.
    renderBankItem();
    await waitFor(
      () => {
        expect(screen.getByText("COFFEE SHOP")).toBeInTheDocument();
      },
      { timeout: 4000 },
    );
    const dataRow = firstDataRow();
    const legCell = within(dataRow).getAllByRole("cell")[8] as HTMLElement;
    expect(legCell.textContent).toContain("Unpaired");
  });

  it("pre-fills the row-end Edit dialog with the leg override (§12.7zxh)", async () => {
    const onRowLegOverride = vi.fn();
    renderBankItem(
      {
        rowLegOverrides: { "2026-01-05|COFFEE SHOP": "inflow" },
      },
      { onRowLegOverride },
    );
    await waitFor(
      () => {
        expect(screen.getByText("COFFEE SHOP")).toBeInTheDocument();
      },
      { timeout: 4000 },
    );
    // Open the row-end Edit dialog — the Leg select pre-fills the user's
    // own effective value (the override wins over the derived stamp).
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    await waitFor(() => {
      expect(screen.getByRole("dialog")).toBeInTheDocument();
    });
    expect(screen.getByLabelText("Leg for this row")).toHaveTextContent(
      "Inflow",
    );
  });

  it("the rows grid renders without categories (legacy stubs)", async () => {
    renderBankItem();
    await waitFor(
      () => {
        expect(screen.getByText("COFFEE SHOP")).toBeInTheDocument();
      },
      { timeout: 4000 },
    );
    expect(screen.getByLabelText("Select all rows")).toBeInTheDocument();
  });

  it("marks a derived suggested category cell (§12.7zw-next)", async () => {
    renderBankItem(
      {
        preview: preview({
          kind: "bank_statement",
          fields: {
            account: "Navy Federal Checking",
            rows: [
              {
                date: "2026-01-05",
                description: "COFFEE SHOP",
                amount: "-4.50",
              },
            ],
            rows_status: [
              {
                duplicate: false,
                errors: [],
                category: "Rent",
                category_source: "fallback",
              },
            ],
          },
        }),
      },
      { categories: CATEGORIES },
    );
    await waitFor(
      () => {
        expect(screen.getByText("COFFEE SHOP")).toBeInTheDocument();
      },
      { timeout: 4000 },
    );
    // The derived category renders ("Rent") with the amber Suggested marker
    // — the "— suggested —" placeholder retired.
    expect(screen.getByText("Rent")).toBeInTheDocument();
    expect(screen.getAllByText("Suggested").length).toBeGreaterThan(0);
  });

  it("opens the row-end Edit dialog and routes its Apply (§12.7zw-next)", async () => {
    const onRowCategoryOverride = vi.fn();
    renderBankItem({}, { categories: CATEGORIES, onRowCategoryOverride });
    await waitFor(
      () => {
        expect(screen.getByText("COFFEE SHOP")).toBeInTheDocument();
      },
      { timeout: 4000 },
    );
    // The row-end Edit button (destructive red) — the prominent affordance.
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText("Category for this row"));
    fireEvent.click(screen.getByRole("option", { name: "Entertainment" }));
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    expect(onRowCategoryOverride).toHaveBeenCalledWith(
      "2026-01-05|COFFEE SHOP",
      "Entertainment",
    );
  });

  it("Cancel on the row-end Edit dialog closes without routing (§12.7zw-next)", async () => {
    const onRowCategoryOverride = vi.fn();
    renderBankItem({}, { categories: CATEGORIES, onRowCategoryOverride });
    await waitFor(
      () => {
        expect(screen.getByText("COFFEE SHOP")).toBeInTheDocument();
      },
      { timeout: 4000 },
    );
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(onRowCategoryOverride).not.toHaveBeenCalled();
  });

  it("selects rows and bulk-applies a category during the import review (§12.7zn)", async () => {
    const onRowCategoryOverride = vi.fn();
    renderBankItem(
      {
        preview: preview({
          kind: "bank_statement",
          fields: {
            account: "Navy Federal Checking",
            rows: [
              {
                date: "2026-01-05",
                description: "COFFEE SHOP",
                amount: "-4.50",
                account: "EveryDay Checking - 7077096985",
              },
              { date: "2026-01-06", description: "PAYROLL", amount: "3200.00" },
            ],
            rows_status: [
              { duplicate: false, errors: [] },
              { duplicate: true, errors: [] },
            ],
          },
          account_labels: ["EveryDay Checking - 7077096985"],
          account_matches: [ACCOUNT],
        }),
        editedFields: { account: "Navy Federal Checking" },
      },
      { categories: CATEGORIES, onRowCategoryOverride },
    );
    await waitFor(
      () => {
        expect(screen.getByText("COFFEE SHOP")).toBeInTheDocument();
      },
      { timeout: 4000 },
    );
    // Select every row via the header checkbox.
    fireEvent.click(screen.getByLabelText("Select all rows"));
    expect(screen.getByText("2 of 2 selected")).toBeInTheDocument();
    // The bulk Apply dropdown writes each selected row's override.
    fireEvent.click(screen.getByLabelText("Apply Category to selected"));
    fireEvent.click(screen.getAllByText("Food & Dining").at(-1) as HTMLElement);
    expect(onRowCategoryOverride).toHaveBeenCalledWith(
      "2026-01-05|COFFEE SHOP",
      "Food & Dining",
    );
    expect(onRowCategoryOverride).toHaveBeenCalledWith(
      "2026-01-06|PAYROLL",
      "Food & Dining",
    );
  });

  it("selects rows and bulk-applies a source during the import review (§12.7zo)", async () => {
    const onRowSourceOverride = vi.fn();
    renderBankItem(
      {
        preview: preview({
          kind: "bank_statement",
          fields: {
            account: "Navy Federal Checking",
            rows: [
              {
                date: "2026-01-05",
                description: "COFFEE SHOP",
                amount: "-4.50",
                account: "EveryDay Checking - 7077096985",
              },
              { date: "2026-01-06", description: "PAYROLL", amount: "3200.00" },
            ],
            rows_status: [
              { duplicate: false, errors: [] },
              { duplicate: true, errors: [] },
            ],
          },
          account_labels: ["EveryDay Checking - 7077096985"],
          account_matches: [ACCOUNT],
        }),
        editedFields: { account: "Navy Federal Checking" },
      },
      { sources: SOURCES, onRowSourceOverride },
    );
    await waitFor(
      () => {
        expect(screen.getByText("COFFEE SHOP")).toBeInTheDocument();
      },
      { timeout: 4000 },
    );
    // Select every row via the header checkbox.
    fireEvent.click(screen.getByLabelText("Select all rows"));
    expect(screen.getByText("2 of 2 selected")).toBeInTheDocument();
    // The bulk Apply dropdown writes each selected row's source override.
    fireEvent.click(screen.getByLabelText("Apply Source to selected"));
    fireEvent.click(screen.getByText("ACME ROBOTICS"));
    expect(onRowSourceOverride).toHaveBeenCalledWith(
      "2026-01-05|COFFEE SHOP",
      7,
    );
    expect(onRowSourceOverride).toHaveBeenCalledWith(
      "2026-01-06|PAYROLL",
      7,
    );
  });

  it("the in-cell Source dropdown commits one onRowSourceOverride (§12.7zo)", async () => {
    const onRowSourceOverride = vi.fn();
    renderBankItem(
      {},
      { sources: SOURCES, onRowSourceOverride },
    );
    await waitFor(
      () => {
        expect(screen.getByText("COFFEE SHOP")).toBeInTheDocument();
      },
      { timeout: 4000 },
    );
    // Cell index 6 = Source: 0 = the selection checkbox, 1 = Date,
    // 2 = Description, 3 = Account, 4 = Amount, 5 = Category.
    const dataRow = firstDataRow();
    const sourceCell = within(dataRow).getAllByRole("cell")[6] as HTMLElement;
    // §12.7zw-next: the double-click opens the in-place editor (the pencil
    // retired).
    fireEvent.doubleClick(sourceCell);
    fireEvent.click(screen.getByLabelText("Edit Source"));
    fireEvent.click(screen.getByText("ACME ROBOTICS"));
    expect(onRowSourceOverride).toHaveBeenCalledWith(
      "2026-01-05|COFFEE SHOP",
      7,
    );
  });

  // -------------------------------------------------------------------------
  // §12.7zp: the bank statement's processing stage (Send to Processing +
  // the processed grid)
  // -------------------------------------------------------------------------

describe("DocumentImportItem — bank processing stage (§12.7zp)", () => {
  function bankPreviewForProcessing(): DocumentPreview {
    return preview({
      kind: "bank_statement",
      fields: {
        account: "Navy Federal Checking",
        rows: [
          {
            date: "2026-01-05",
            description: "COFFEE SHOP",
            amount: "-4.50",
          },
        ],
        rows_status: [{ duplicate: false, errors: [] }],
      },
    });
  }

  function processedResult(
    rows: Partial<ProcessedRow>[] = [],
    enrich: {
      suggestions?: AiCategorySuggestion[];
      suggestError?: string;
    } = {},
  ): ImportProcessResult {
    return {
      rows: rows.map((row, index) => ({
        line: index + 2,
        date: "2026-01-05",
        description: "COFFEE SHOP",
        amount: "-4.50",
        category: "Food & Dining",
        category_source: "bank",
        bucket: "payment",
        account_id: null,
        account: null,
        source_id: null,
        leg: null,
        leg_partner_line: null,
        duplicate: false,
        errors: [],
        ...row,
      })),
      importable: rows.length,
      duplicates: 0,
      transfers_created: 0,
      warnings: [],
      suggestions: enrich.suggestions,
      suggest_error: enrich.suggestError,
    };
  }

  function renderBankProcessed(
    extra: Partial<DocumentQueueItem> = {},
    props: Partial<React.ComponentProps<typeof DocumentImportItem>> = {},
  ) {
    const onProcess = vi.fn();
    const onRowAccountOverride = vi.fn();
    const onRowCategoryOverride = vi.fn();
    const onRowSourceOverride = vi.fn();
    const onAcceptSuggestion =
      props.onAcceptSuggestion ?? vi.fn();
    render(
      <DocumentImportItem
        item={documentItem({
          kind: "bank_statement",
          preview: bankPreviewForProcessing(),
          editedFields: { account: "Navy Federal Checking" },
          ...extra,
        })}
        accounts={[ACCOUNT, OTHER_ACCOUNT]}
        categories={CATEGORIES}
        sources={SOURCES}
        onRowCategoryOverride={onRowCategoryOverride}
        onRowSourceOverride={onRowSourceOverride}
        onRowAccountOverride={onRowAccountOverride}
        onChangeKind={vi.fn()}
        onRetry={vi.fn()}
        onRemove={vi.fn()}
        onEditedFieldChange={vi.fn()}
        onToggleTin={vi.fn()}
        onCommit={vi.fn()}
        onProcess={onProcess}
        onAcceptSuggestion={onAcceptSuggestion}
        {...props}
      />,
    );
    return { onProcess, onRowAccountOverride, onRowCategoryOverride, onRowSourceOverride, onAcceptSuggestion };
  }

  it("renders the processed grid instead of the bank rows grid once processed", () => {
    renderBankProcessed({ processed: processedResult([{}]) });
    expect(screen.getByText("COFFEE SHOP")).toBeInTheDocument();
    expect(screen.getByText("1 importable")).toBeInTheDocument();
    expect(screen.getByText("payment")).toBeInTheDocument();
    // §12.7zzz3: on the processed table the button re-processes.
    expect(
      screen.getByRole("button", { name: "Re-process" }),
    ).toBeInTheDocument();
  });

  it("branches the process button on the visible table (§12.7zzz3)", () => {
    // The STAGED table: "Send to Processing" (enabled).
    renderBankProcessed();
    expect(
      screen.getByRole("button", { name: "Send to Processing" }),
    ).toBeEnabled();
    cleanup();
    // The PROCESSED table: the SAME button becomes "Re-process" (enabled —
    // the plan rebuilds from the current override state).
    renderBankProcessed({ processed: processedResult([{}]) });
    expect(
      screen.getByRole("button", { name: "Re-process" }),
    ).toBeEnabled();
  });

  it("routes the process POST through onProcess", () => {
    const { onProcess } = renderBankProcessed();
    fireEvent.click(screen.getByRole("button", { name: "Send to Processing" }));
    expect(onProcess).toHaveBeenCalledTimes(1);
  });

  it("hides the button on non-bank kinds (the W2 has no rows grid)", () => {
    render(
      <DocumentImportItem
        item={documentItem({})}
        onChangeKind={vi.fn()}
        onRetry={vi.fn()}
        onRemove={vi.fn()}
        onEditedFieldChange={vi.fn()}
        onToggleTin={vi.fn()}
        onCommit={vi.fn()}
        onProcess={vi.fn()}
      />,
    );
    expect(
      screen.queryByRole("button", { name: "Send to Processing" }),
    ).not.toBeInTheDocument();
  });

  it("applies an Edit Selected choice through the row overrides + onProcess", () => {
    const { onProcess, onRowAccountOverride } = renderBankProcessed({
      processed: processedResult([{}]),
    });
    // Select the row, open the dialog, apply an account re-link.
    const checkboxes = screen.getAllByLabelText(/Select row/);
    fireEvent.click(checkboxes[0] as HTMLElement);
    fireEvent.click(screen.getByRole("button", { name: /Edit selected \(1\)/ }));
    fireEvent.click(screen.getByLabelText("Account to apply"));
    fireEvent.click(screen.getByRole("option", { name: "NFCU EveryDay Checking" }));
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    // The plan row's line is the STATEMENT-level index (row 0 → line 2);
    // the dialog's choice routes through the row key.
    expect(onRowAccountOverride).toHaveBeenCalledWith(
      "2026-01-05|COFFEE SHOP",
      11,
    );
    expect(onProcess).toHaveBeenCalledTimes(1);
  });

  it("routes the dialog's category choice through onRowCategoryOverride", () => {
    const { onRowCategoryOverride, onProcess } = renderBankProcessed({
      processed: processedResult([{}]),
    });
    const checkboxes = screen.getAllByLabelText(/Select row/);
    fireEvent.click(checkboxes[0] as HTMLElement);
    fireEvent.click(screen.getByRole("button", { name: /Edit selected \(1\)/ }));
    fireEvent.click(screen.getByLabelText("Category to apply"));
    fireEvent.click(screen.getByRole("option", { name: "Entertainment" }));
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    expect(onRowCategoryOverride).toHaveBeenCalledWith(
      "2026-01-05|COFFEE SHOP",
      "Entertainment",
    );
    expect(onProcess).toHaveBeenCalledTimes(1);
  });

  it("marks a suggested category cell on the processed grid", () => {
    renderBankProcessed({
      processed: processedResult([
        { category_source: "fallback", category: "Other Expenses" },
      ]),
    });
    // The suggested marker rides the Category cell (amber "Suggested").
    expect(screen.getAllByText("Suggested").length).toBeGreaterThan(0);
  });

  it("renders the panel's carried proposals and routes their Accept", () => {
    const { onAcceptSuggestion } = renderBankProcessed(
      {
        processed: processedResult([{}], {
          suggestions: [
            {
              pattern: "coffee shop",
              category: "Food & Dining",
              create_category: false,
              is_income: false,
              examples: ["COFFEE SHOP"],
              reason: "",
            },
          ],
        }),
      },
      { onAcceptSuggestion: vi.fn() },
    );
    expect(screen.getByText("AI category suggestions")).toBeInTheDocument();
    expect(
      screen.getByText(/"coffee shop" → Food & Dining/),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Accept" }));
    expect(onAcceptSuggestion).toHaveBeenCalledWith(
      expect.objectContaining({ pattern: "coffee shop" }),
    );
  });

  it("shows the fail-safe error inline from the process response", () => {
    renderBankProcessed({
      processed: processedResult([{}], {
        suggestions: [],
        suggestError: "Fail-safe: LLM down.",
      }),
    });
    expect(screen.getByText("Fail-safe: LLM down.")).toBeInTheDocument();
  });
});
});