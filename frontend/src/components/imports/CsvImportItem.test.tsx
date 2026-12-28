import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { CsvImportItem } from "@/components/imports/CsvImportItem";
import { firstDataRow } from "@/test/grid";
import { api } from "@/lib/api";
import type { CsvQueueItem } from "@/lib/importQueue";
import type {
  Account,
  AiCategorySuggestion,
  Category,
  ImportPreview,
  ImportPreviewRow,
  ImportProcessResult,
  IncomeSource,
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
    name: "Debt Payments",
    description: "Credit cards, loans",
    is_income: false,
    parent_category: null,
    usage_count: 0,
  },
  {
    id: 3,
    name: "Other Income",
    description: "Other sources of income",
    is_income: true,
    parent_category: null,
    usage_count: 0,
  },
];

function row(overrides: Partial<ImportPreviewRow> = {}): ImportPreviewRow {
  return {
    line: 1,
    date: "2026-03-29",
    description: "COFFEE SHOP",
    amount: "-4.50",
    category: "Food & Dining",
    category_source: "bank",
    bank_category: "Coffee",
    bucket: null,
    leg: null,
    leg_partner_line: null,
    source_id: null,
    duplicate: false,
    errors: [],
    ...overrides,
  };
}

function preview(
  rows: ImportPreviewRow[],
  warnings: string[] = [],
): ImportPreview {
  return {
    columns: ["Date", "Description", "Amount", "Category"],
    mapping: {
      date: "Date",
      description: "Description",
      amount: "Amount",
      debit: null,
      credit: null,
      category: "Category",
    },
    rows,
    warnings,
    total_rows: rows.length,
    valid_rows: rows.filter(
      (item) => item.errors.length === 0 && !item.duplicate,
    ).length,
    duplicate_rows: rows.filter((item) => item.duplicate).length,
    invalid_rows: rows.filter((item) => item.errors.length > 0).length,
    new_category_rows: rows.filter(
      (item) =>
        item.errors.length === 0 &&
        !item.duplicate &&
        item.category_source === "new",
    ).length,
    account_match: null,
  };
}

function csvItem(overrides: Partial<CsvQueueItem> = {}): CsvQueueItem {
  return {
    key: "exports/capital-one.csv|100|1000",
    path: "exports/capital-one.csv",
    size: 100,
    lastModified: 1000,
    status: "queued",
    error: null,
    pipeline: "csv",
    account: "capital-one-2026",
    csvText: "Date,Description,Amount\n2026-01-15,COFFEE SHOP,-4.50\n",
    accountId: null,
    preview: null,
    overrides: {},
    processed: null,
    commitResult: null,
    ...overrides,
  };
}

interface ItemHandlers {
  onAccountChange: (account: string) => void;
  onAccountSelectionChange: (accountId: number | null) => void;
  onPreview: () => void;
  onOverride: (line: number, category: string) => void;
  onSourceOverride?: (line: number, sourceId: number | null) => void;
  onAccountOverride?: (line: number, accountId: number | null) => void;
  onCategoryCreated: (name: string) => void;
  onCommit: () => void;
  onProcess?: () => void;
  /** §12.7zv: the processed stage's accept-suggestion relay. */
  onAcceptSuggestion?: (suggestion: unknown) => void;
  onRemove: () => void;
  onRetry: () => void;
  /** The accounts prop (§12.7zp: the Edit dialog's account list). */
  accounts?: Account[];
}

/** The processed result with an optional Enrich half (§12.7zv). */
function processedResult(
  rows: Partial<ProcessedRow>[] = [],
  enrich: {
    suggestions?: AiCategorySuggestion[];
    suggestError?: string;
  } = {},
): ImportProcessResult {
  return {
    rows: rows.map((row, index) => ({
      line: index + 1,
      date: "2026-01-15",
      description: "Coffee shop",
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

function renderItem(
  item: CsvQueueItem,
  overrides: Partial<ItemHandlers> = {},
) {
  const handlers: ItemHandlers = {
    onAccountChange: vi.fn(),
    onAccountSelectionChange: vi.fn(),
    onPreview: vi.fn(),
    onOverride: vi.fn(),
    onSourceOverride: vi.fn(),
    onAccountOverride: vi.fn(),
    onCategoryCreated: vi.fn(),
    onCommit: vi.fn(),
    onProcess: vi.fn(),
    onRemove: vi.fn(),
    onRetry: vi.fn(),
    ...overrides,
  };
  const accounts = handlers.accounts ?? [];
  render(
    <CsvImportItem
      item={item}
      categories={CATEGORIES}
      sources={SOURCES}
      accounts={accounts}
      {...handlers}
    />,
  );
  return handlers;
}

beforeEach(() => {
  vi.clearAllMocks();
});

describe("CsvImportItem — pre-preview account choice", () => {
  it("shows the account input pre-filled with the default and the hint", () => {
    renderItem(csvItem());
    const input = screen.getByLabelText("Account");
    expect(input).toHaveValue("capital-one-2026");
    expect(
      screen.getByText(
        /Used to fingerprint rows for duplicate detection/,
      ),
    ).toBeInTheDocument();
  });

  it("routes account edits to the parent before the preview", () => {
    const handlers = renderItem(csvItem());
    fireEvent.change(screen.getByLabelText("Account"), {
      target: { value: "Capital One" },
    });
    expect(handlers.onAccountChange).toHaveBeenCalledWith("Capital One");
  });

  it("waits for the explicit Preview click", () => {
    const handlers = renderItem(csvItem());
    expect(api.post).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: /^Preview$/i }));
    expect(handlers.onPreview).toHaveBeenCalledTimes(1);
  });
});

describe("CsvImportItem — preview body", () => {
  function renderItemWithPreview(
    rows: ImportPreviewRow[],
    warnings: string[] = [],
    extra: Partial<CsvQueueItem> = {},
  ) {
    const handlers = renderItem(
      csvItem({
        status: "review",
        preview: preview(rows, warnings),
        ...extra,
      }),
    );
    return handlers;
  }

  it("renders the summary badges from importSummary", () => {
    renderItemWithPreview([
      row(),
      row({ line: 2, duplicate: true }),
      row({ line: 3, errors: ["Missing date"], amount: "" }),
      row({
        line: 4,
        category: "Other Expenses",
        category_source: "fallback",
        bank_category: null,
    bucket: null,
    leg: null,
    leg_partner_line: null,
    source_id: null,
      }),
    ]);
    expect(screen.getByText("Total: 4")).toBeInTheDocument();
    // Badge text splits across nodes ("Ready: " + count) — match loosely.
    expect(screen.getByText(/^Ready: \d+$/)).toBeInTheDocument();
    expect(screen.getByText(/^Duplicates: \d+$/)).toBeInTheDocument();
    expect(screen.getByText(/^Invalid: \d+$/)).toBeInTheDocument();
    expect(screen.getByText(/^Needs review: \d+$/)).toBeInTheDocument();
  });

  it("renders the preview warnings alert", () => {
    renderItemWithPreview([row()], ["3 row(s) exceeded the 5,000-row cap."]);
    expect(screen.getByText("Preview warnings")).toBeInTheDocument();
    expect(
      screen.getByText("3 row(s) exceeded the 5,000-row cap."),
    ).toBeInTheDocument();
  });

  it("renders the rows grid (async AG Grid)", async () => {
    renderItemWithPreview([row()]);
    expect(await screen.findByText("COFFEE SHOP")).toBeInTheDocument();
    expect(await screen.findByText("Bank")).toBeInTheDocument();
  });

  it("marks a suggested category cell in the preview grid (§12.7zw-next)", () => {
    renderItemWithPreview([
      row({ category: "Other Expenses", category_source: "fallback" }),
    ]);
    // The amber "Suggested" marker rides the derived category cell.
    expect(screen.getAllByText("Suggested").length).toBeGreaterThan(0);
  });

  it("opens the row-end Edit dialog and routes its Apply (§12.7zw-next)", () => {
    const handlers = renderItemWithPreview([
      row({ category_source: "new" }),
    ]);
    // The row-end Edit button (destructive red) is the prominent
    // affordance beside the per-cell double-click.
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    // The dialog pre-fills the row's own category ("new" source shows the
    // current pick selected) — change it and Apply.
    fireEvent.click(screen.getByLabelText("Category for this row"));
    fireEvent.click(screen.getByRole("option", { name: "Debt Payments" }));
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    expect(handlers.onOverride).toHaveBeenCalledWith(1, "Debt Payments");
  });

  it("Cancel on the row-end Edit dialog closes without routing (§12.7zw-next)", () => {
    const handlers = renderItemWithPreview([row()]);
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(handlers.onOverride).not.toHaveBeenCalled();
  });

  it("renders the leg override in the Leg column (§12.7zxh)", () => {
    // The row-end Edit dialog's leg choice rides the commit — the preview
    // grid must show it, not just the derived stamp (the reported "role
    // not reflected" bug). The row's derived leg is the neutral
    // "transfer"; the override "outflow" wins the cell.
    renderItemWithPreview([row({ leg: "transfer" })], [], {
      legOverrides: { 1: "outflow" },
    });
    const dataRow = firstDataRow();
    const cells = within(dataRow).getAllByRole("cell");
    expect(cells.some((cell) => cell.textContent?.includes("Paired"))).toBe(
      true,
    );
  });

  it("pre-fills the row-end Edit dialog with the leg override (§12.7zxh)", () => {
    renderItemWithPreview([row({ leg: "transfer" })], [], {
      legOverrides: { 1: "inflow" },
    });
    // Open the row-end Edit dialog — the Leg select pre-fills the user's
    // own effective value (the override wins over the derived stamp).
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(screen.getByLabelText("Leg for this row")).toHaveTextContent(
      "Inflow",
    );
  });

  it("renders Unpaired when the row has no derived leg", () => {
    // The locked display rule: the Leg column says only "Paired" or
    // "Unpaired" — a null leg (and the neutral "transfer" stamp) renders
    // the Unpaired badge.
    renderItemWithPreview([row(), row({ line: 2, leg: "transfer" })], []);
    const cells = within(firstDataRow()).getAllByRole("cell");
    expect(cells.some((cell) => cell.textContent?.includes("Unpaired"))).toBe(
      true,
    );
  });

  it("renders the invalid-rows block with the line errors", () => {
    renderItemWithPreview([
      row(),
      row({ line: 2, errors: ["Missing date"], amount: "" }),
    ]);
    expect(screen.getByText(/Invalid rows \(1\)/)).toBeInTheDocument();
    expect(screen.getByText(/Line 2:/)).toBeInTheDocument();
    expect(screen.getByText(/Missing date/)).toBeInTheDocument();
  });

  it("commits the buildCommitRows payload through the parent", () => {
    // §12.7zzz3: the Commit button renders ONLY on the processed table —
    // the staged table's job is fixing the flags.
    const handlers = renderItemWithPreview(
      [row(), row({ line: 2, duplicate: true })],
      [],
      { processed: processedResult([{}]) },
    );
    const commit = screen.getByRole("button", { name: /^Import 1 transaction/ });
    expect(commit).toBeEnabled();
    fireEvent.click(commit);
    expect(handlers.onCommit).toHaveBeenCalledTimes(1);
  });

  it("hides the commit button on the staged table (the Commit gate, §12.7zzz3)", () => {
    renderItemWithPreview([row(), row({ line: 2, duplicate: true })]);
    // The staged table shows the process button + no commit — the
    // processed table is the only surface that imports.
    expect(
      screen.getByRole("button", { name: "Send to Processing" }),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /^Import \d+ transaction/ }),
    ).not.toBeInTheDocument();
  });

  it("disables the commit when no rows are committable", () => {
    renderItemWithPreview(
      [
        row({
          category: "Merchandise",
          category_source: "new",
          bank_category: "Merchandise",
          bucket: null,
          leg: null,
          leg_partner_line: null,
          source_id: null,
        }),
      ],
      [],
      { processed: processedResult() },
    );
    expect(
      screen.getByRole("button", { name: /^Import 0 transaction/ }),
    ).toBeDisabled();
    expect(
      screen.getByText(/need a category decision/),
    ).toBeInTheDocument();
  });

  it("routes per-line overrides through onOverride", () => {
    const handlers = renderItemWithPreview([
      row({
        category: "Other Expenses",
        category_source: "fallback",
        bank_category: null,
    bucket: null,
    leg: null,
    leg_partner_line: null,
    source_id: null,
      }),
    ]);
    fireEvent.click(
      screen.getByRole("combobox", { name: "Category for line 1" }),
    );
    fireEvent.click(screen.getByText("Debt Payments"));
    expect(handlers.onOverride).toHaveBeenCalledWith(1, "Debt Payments");
  });

  it("selects rows and bulk-applies a category during the import review (§12.7zn)", () => {
    const handlers = renderItemWithPreview([
      row(),
      row({ line: 2, description: "PAYROLL", amount: "3200.00", category_source: "rule" }),
      row({ line: 3, description: "GAS", amount: "-40.00" }),
    ]);
    // Select the first two rows via the grid's checkbox column.
    const checkboxes = screen.getAllByLabelText(/Select row/);
    fireEvent.click(checkboxes[0] as HTMLElement);
    fireEvent.click(checkboxes[1] as HTMLElement);
    expect(screen.getByText("2 of 3 selected")).toBeInTheDocument();
    // The bulk Apply dropdown writes each selected row's override.
    fireEvent.click(screen.getByLabelText("Apply Category to selected"));
    fireEvent.click(screen.getAllByText("Debt Payments").at(-1) as HTMLElement);
    expect(handlers.onOverride).toHaveBeenCalledWith(1, "Debt Payments");
    expect(handlers.onOverride).toHaveBeenCalledWith(2, "Debt Payments");
  });

  it("the in-cell Category dropdown commits one onOverride (§12.7zn)", () => {
    const handlers = renderItemWithPreview([row()]);
    // Cell index 5 = Category: 0 = the selection checkbox, 1 = Line,
    // 2 = Date, 3 = Description, 4 = Amount.
    const dataRow = firstDataRow();
    const categoryCell = within(dataRow).getAllByRole("cell")[5] as HTMLElement;
    // §12.7zw-next: the double-click opens the in-place editor (the pencil
    // retired).
    fireEvent.doubleClick(categoryCell);
    fireEvent.click(screen.getByLabelText("Edit Category"));
    fireEvent.click(screen.getAllByText("Debt Payments").at(-1) as HTMLElement);
    expect(handlers.onOverride).toHaveBeenCalledWith(1, "Debt Payments");
  });

  it("selects rows and bulk-applies a source during the import review (§12.7zo)", () => {
    const handlers = renderItemWithPreview([
      row({ description: "ACME PAYROLL", amount: "3200.00", category: "Salary", category_source: "rule", bank_category: null }),
      row({ line: 2, description: "COFFEE SHOP", amount: "-4.50" }),
    ]);
    const checkboxes = screen.getAllByLabelText(/Select row/);
    fireEvent.click(checkboxes[0] as HTMLElement);
    fireEvent.click(checkboxes[1] as HTMLElement);
    expect(screen.getByText("2 of 2 selected")).toBeInTheDocument();
    // The bulk Apply dropdown writes each selected row's source override.
    fireEvent.click(screen.getByLabelText("Apply Source to selected"));
    fireEvent.click(screen.getByText("ACME ROBOTICS"));
    expect(handlers.onSourceOverride).toHaveBeenCalledWith(1, 7);
    expect(handlers.onSourceOverride).toHaveBeenCalledWith(2, 7);
  });

  it("the in-cell Source dropdown commits one onSourceOverride (§12.7zo)", () => {
    const handlers = renderItemWithPreview([row()]);
    // Cell index 6 = Source (0 = checkbox, 1 = Line, 2 = Date,
    // 3 = Description, 4 = Amount, 5 = Category).
    const dataRow = firstDataRow();
    const sourceCell = within(dataRow).getAllByRole("cell")[6] as HTMLElement;
    // §12.7zw-next: the double-click opens the in-place editor (the pencil
    // retired).
    fireEvent.doubleClick(sourceCell);
    fireEvent.click(screen.getByLabelText("Edit Source"));
    fireEvent.click(screen.getByText("ACME ROBOTICS"));
    expect(handlers.onSourceOverride).toHaveBeenCalledWith(1, 7);
  });

  it("creates a category and re-previews via the mapping panel", async () => {
    const handlers = renderItemWithPreview([
      row({
        category: "Merchandise",
        category_source: "new",
        bank_category: "Merchandise",
    bucket: null,
    leg: null,
    leg_partner_line: null,
    source_id: null,
      }),
    ]);
    vi.mocked(api.post).mockResolvedValue({ id: 9, name: "Merchandise" });
    fireEvent.click(screen.getByRole("button", { name: "Create category" }));
    await waitFor(() => {
      expect(api.post).toHaveBeenCalledWith("/api/tracker/categories", {
        name: "Merchandise",
        description: "",
        is_income: false,
      });
    });
    await waitFor(() => {
      expect(handlers.onPreview).toHaveBeenCalled();
    });
  });

  it("reports the created name via onCategoryCreated and still re-previews", async () => {
    const handlers = renderItemWithPreview([
      row({
        category: "Merchandise",
        category_source: "new",
        bank_category: "Merchandise",
    bucket: null,
    leg: null,
    leg_partner_line: null,
    source_id: null,
      }),
    ]);
    vi.mocked(api.post).mockResolvedValue({ id: 9, name: "Merchandise" });
    fireEvent.click(screen.getByRole("button", { name: "Create category" }));
    await waitFor(() => {
      expect(handlers.onCategoryCreated).toHaveBeenCalledWith("Merchandise");
      expect(handlers.onPreview).toHaveBeenCalled();
    });
  });

  it("creates a TYPED category name via the mapping panel's input", async () => {
    const handlers = renderItemWithPreview([
      row({
        category: "Merchandise",
        category_source: "new",
        bank_category: "Merchandise",
    bucket: null,
    leg: null,
    leg_partner_line: null,
    source_id: null,
      }),
    ]);
    vi.mocked(api.post).mockResolvedValue({ id: 9, name: "Shopping" });
    fireEvent.change(screen.getByLabelText(/Create as/), {
      target: { value: "Shopping" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create category" }));
    await waitFor(() => {
      expect(api.post).toHaveBeenCalledWith("/api/tracker/categories", {
        name: "Shopping",
        description: "",
        is_income: false,
      });
    });
    await waitFor(() => {
      expect(handlers.onCategoryCreated).toHaveBeenCalledWith("Shopping");
      expect(handlers.onPreview).toHaveBeenCalled();
    });
  });

  it("maps an alias and re-previews via the mapping panel", async () => {
    const handlers = renderItemWithPreview([
      row({
        category: "Merchandise",
        category_source: "new",
        bank_category: "Merchandise",
    bucket: null,
    leg: null,
    leg_partner_line: null,
    source_id: null,
      }),
    ]);
    vi.mocked(api.post).mockResolvedValue({
      aliases: [{ key: "merchandise", bank_category: "Merchandise", category: "Debt Payments" }],
    });
    fireEvent.click(
      screen.getByRole("combobox", {
        name: 'Map "Merchandise" to an existing category',
      }),
    );
    fireEvent.click(screen.getByText("Debt Payments"));
    fireEvent.click(screen.getByRole("button", { name: "Map" }));
    await waitFor(() => {
      expect(api.post).toHaveBeenCalledWith("/api/imports/aliases", {
        bank_category: "Merchandise",
        category: "Debt Payments",
      });
    });
    await waitFor(() => {
      expect(handlers.onPreview).toHaveBeenCalled();
    });
  });
});

describe("CsvImportItem — account change after preview", () => {
  it("does not route the edit until Preview again is clicked", () => {
    const handlers = renderItem(
      csvItem({ status: "review", preview: preview([row()]) }),
    );
    fireEvent.change(screen.getByLabelText("Account"), {
      target: { value: "Capital One" },
    });
    expect(handlers.onAccountChange).not.toHaveBeenCalled();
    const again = screen.getByRole("button", { name: /Preview again/i });
    fireEvent.click(again);
    expect(handlers.onAccountChange).toHaveBeenCalledWith("Capital One");
    expect(handlers.onPreview).toHaveBeenCalledTimes(1);
  });

  it("hides Preview again while the account matches the previewed one", () => {
    renderItem(csvItem({ status: "review", preview: preview([row()]) }));
    expect(
      screen.queryByRole("button", { name: /Preview again/i }),
    ).not.toBeInTheDocument();
  });
});

describe("CsvImportItem — lifecycle states", () => {
  it("shows the parsing state while previewing without a preview", () => {
    renderItem(csvItem({ status: "previewing" }));
    expect(screen.getByRole("status")).toBeInTheDocument();
    expect(screen.getByText("Parsing the CSV…")).toBeInTheDocument();
  });

  it("shows the error alert with Retry on a failed preview", () => {
    const handlers = renderItem(
      csvItem({ status: "error", error: "Could not parse the CSV." }),
    );
    expect(screen.getByText("Preview failed")).toBeInTheDocument();
    expect(screen.getByText("Could not parse the CSV.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /^Retry$/i }));
    expect(handlers.onRetry).toHaveBeenCalledTimes(1);
  });

  it("shows the commit result summary with the batch id", () => {
    renderItem(
      csvItem({
        status: "committed",
        preview: preview([row()]),
        commitResult: {
          imported: 1,
          skipped_duplicates: 0,
          transaction_ids: [4],
          skipped_lines: [],
          batch_id: 12,
        },
      }),
    );
    expect(
      screen.getByText((content) =>
        content.startsWith("Imported 1 transaction(s)."),
      ),
    ).toBeInTheDocument();
    expect(screen.getByText(/\(batch #12\)/)).toBeInTheDocument();
  });

  it("removes the item via onRemove", () => {
    const handlers = renderItem(csvItem());
    fireEvent.click(screen.getByRole("button", { name: /Remove/i }));
    expect(handlers.onRemove).toHaveBeenCalledTimes(1);
  });

  it("surfaces a failed commit in the error alert with Retry", () => {
    const handlers = renderItem(
      csvItem({
        status: "error",
        error: "Commit rejected: category not found.",
        preview: preview([row()]),
      }),
    );
    expect(
      screen.getByText("Commit rejected: category not found."),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /^Retry$/i }));
    expect(handlers.onRetry).toHaveBeenCalledTimes(1);
  });
});

describe("CsvImportItem — empty rows", () => {
  it("shows the grid's empty message when no rows parsed", async () => {
    renderItem(csvItem({ status: "review", preview: preview([]) }));
    expect(
      await screen.findByText("No rows parsed from this file."),
    ).toBeInTheDocument();
  });
});

const ACCOUNT: Account = {
  id: 7,
  institution: "Capital One",
  kind: "credit_card",
  account_number: "6132",
  label: "Capital One Card 6132",
  is_asset: false,
  interest_rate_percent: null,
  lender: "",
  loan_number: "",
  notes: "",
  transaction_count: 0,
  created_at: "2026-12-22T00:00:00Z",
  updated_at: "2026-12-22T00:00:00Z",
};

describe("CsvImportItem — account match suggestion", () => {
  function renderItemWithMatch(match: Account | null, extra: Partial<CsvQueueItem> = {}) {
    const handlers: ItemHandlers = {
      onAccountChange: vi.fn(),
      onAccountSelectionChange: vi.fn(),
      onPreview: vi.fn(),
      onOverride: vi.fn(),
      onCategoryCreated: vi.fn(),
      onCommit: vi.fn(),
      onRemove: vi.fn(),
      onRetry: vi.fn(),
    };
    render(
      <CsvImportItem
        item={csvItem({
          status: "review",
          preview: { ...preview([row()]), account_match: match },
          ...extra,
        })}
        categories={CATEGORIES}
        accounts={[ACCOUNT]}
        {...handlers}
      />,
    );
    return handlers;
  }

  it("pre-selects the matched account in the bind Select", () => {
    renderItemWithMatch(ACCOUNT);
    const trigger = screen.getByRole("combobox", {
      name: "Bind the committed rows to a Banking account",
    });
    expect(trigger.textContent).toContain("Capital One Card 6132");
  });

  it("shows the matched-account hint on the bind field", () => {
    renderItemWithMatch(ACCOUNT);
    expect(
      screen.getByText(/Matches the existing account/),
    ).toBeInTheDocument();
  });

  it("shows the missing-account alert when nothing matches", () => {
    renderItemWithMatch(null);
    expect(screen.getByText("Account missing")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Create a new account" }),
    ).toBeInTheDocument();
  });

  it("the create-account form posts the account and pre-selects it", async () => {
    const post = vi.mocked(api.post);
    post.mockResolvedValue(ACCOUNT as never);
    renderItemWithMatch(null);
    fireEvent.click(screen.getByRole("button", { name: "Create a new account" }));
    fireEvent.change(screen.getByLabelText("Institution"), {
      target: { value: "Capital One" },
    });
    // The number field pre-fills from the label's 4+ digit run ("2026");
    // the label falls back to the CSV's account label when blank.
    fireEvent.click(screen.getByRole("button", { name: "Create account" }));
    await waitFor(() =>
      expect(post).toHaveBeenCalledWith(
        "/api/accounts",
        expect.objectContaining({
          institution: "Capital One",
          label: "capital-one-2026",
          account_number: "2026",
          display_name: "",
        }),
      ),
    );
  });

  it("the create-account button opens the form and Cancel closes it", () => {
    renderItemWithMatch(null);
    fireEvent.click(screen.getByRole("button", { name: "Create a new account" }));
    expect(screen.getByLabelText("Institution")).toBeInTheDocument();
    // The label defaults to the CSV's account label.
    expect(screen.getByLabelText("Label")).toHaveValue("capital-one-2026");
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByLabelText("Institution")).toBeNull();
    expect(
      screen.getByRole("button", { name: "Create a new account" }),
    ).toBeInTheDocument();
  });
});
// ---------------------------------------------------------------------------
// §12.7y-next: the AI suggestion wiring (suggest + accept POSTs)
// ---------------------------------------------------------------------------

describe("CsvImportItem — AI suggestions (§12.7zv)", () => {
  // The mapping panel's AI suggestion card retired into the processed
  // stage (§12.7zv): the process response carries the proposals and the
  // ProcessedSuggestionsPanel renders + accepts them. The pre-preview
  // "Ask the AI" ask is gone — no /rules/suggest POST from this item.

  it("posts no /rules/suggest from the item before processing", () => {
    // A pre-preview item renders no AI card at all: the ask folded into
    // "Send to Processing" and the post-process result carries the
    // proposals.
    renderItem(
      csvItem({
        status: "review",
        preview: preview([
          row({
            category_source: "fallback",
            category: "Other Expenses",
            bank_category: null,
            bucket: null,
            leg: null,
            leg_partner_line: null,
            source_id: null,
          }),
        ]),
      }),
    );
    expect(
      screen.queryByRole("button", { name: "Ask the AI" }),
    ).not.toBeInTheDocument();
    expect(api.post).not.toHaveBeenCalled();
  });

  it("shows the fail-safe error inline from the process response", () => {
    // The Enrich half's fail-safe error renders inline on the processed
    // panel (the process response carries it; the panel degrades to the
    // manual create/map decisions).
    renderItem(
      csvItem({
        status: "review",
        preview: preview([row()]),
        processed: processedResult([{}], {
          suggestions: [],
          suggestError: "Fail-safe: LLM_HOST is not configured",
        }),
      }),
    );
    expect(
      screen.getByText(/Fail-safe: LLM_HOST is not configured/),
    ).toBeInTheDocument();
  });

  it("renders the panel's carried proposals and routes their Accept", () => {
    const handlers = renderItem(
      csvItem({
        status: "review",
        preview: preview([row()]),
        processed: processedResult([{}], {
          suggestions: [
            {
              pattern: "coffee shop",
              category: "Food & Dining",
              create_category: false,
              is_income: false,
              examples: ["Coffee shop"],
              reason: "It is a coffee shop.",
            },
          ],
        }),
      }),
      { onAcceptSuggestion: vi.fn() },
    );
    expect(screen.getByText("AI category suggestions")).toBeInTheDocument();
    expect(
      screen.getByText(/"coffee shop" → Food & Dining/),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Accept" }));
    expect(handlers.onAcceptSuggestion).toHaveBeenCalledWith(
      expect.objectContaining({ pattern: "coffee shop" }),
    );
  });
});

// ---------------------------------------------------------------------------
// §12.7zp: the processing stage (Send to Processing + the processed grid)
// ---------------------------------------------------------------------------

describe("CsvImportItem — processing stage (§12.7zp)", () => {
  function processedResult(
    rows: Partial<ProcessedRow>[] = [],
  ): ImportProcessResult {
    return {
      rows: rows.map((item, index) => ({
        line: index + 2,
        date: "2026-01-15",
        description: "ACME PAYROLL",
        amount: "2500.00",
        category: "Salary",
        category_source: "bank",
        bucket: "deposit",
        account_id: null,
        account: null,
        source_id: null,
        leg: null,
        leg_partner_line: null,
        duplicate: false,
        errors: [],
        ...item,
      })),
      importable: rows.length,
      duplicates: 0,
      transfers_created: 0,
      warnings: [],
    };
  }

  function renderItemWithProcessed(
    extra: Partial<CsvQueueItem> = {},
  ) {
    return renderItem(
      csvItem({
        status: "review",
        preview: preview([row()]),
        processed: processedResult(),
        ...extra,
      }),
    );
  }

  it("renders the processed grid instead of the preview grid once processed", () => {
    renderItemWithProcessed({
      processed: processedResult([{}]),
    });
    // The processed grid replaces the preview grid + the mapping panel.
    expect(
      screen.getByText(/Processed review/),
    ).toBeInTheDocument();
    expect(screen.getByText("1 importable")).toBeInTheDocument();
    expect(screen.getByText("deposit")).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Ask the AI" }),
    ).not.toBeInTheDocument();
  });

  it("branches the process button on the visible table (§12.7zzz3)", () => {
    // The STAGED table: "Send to Processing" (enabled).
    renderItem(
      csvItem({ status: "review", preview: preview([row()]) }),
    );
    expect(
      screen.getByRole("button", { name: "Send to Processing" }),
    ).toBeEnabled();
    cleanup();
    // The PROCESSED table: the SAME button becomes "Re-process" (enabled —
    // the plan rebuilds from the current override state; the re-process
    // loop the Edit-Selected flow and the suggestion accept already use).
    renderItem(
      csvItem({
        status: "review",
        preview: preview([row()]),
        processed: processedResult([{}]),
      }),
    );
    expect(
      screen.getByRole("button", { name: "Re-process" }),
    ).toBeEnabled();
  });

  it("routes the re-process click through onProcess (§12.7zzz3)", () => {
    const handlers = renderItem(
      csvItem({
        status: "review",
        preview: preview([row()]),
        processed: processedResult([{}]),
      }),
    );
    fireEvent.click(screen.getByRole("button", { name: "Re-process" }));
    expect(handlers.onProcess).toHaveBeenCalledTimes(1);
  });

  it("routes the process POST through onProcess", () => {
    const handlers = renderItem(
      csvItem({ status: "review", preview: preview([row()]) }),
    );
    fireEvent.click(screen.getByRole("button", { name: "Send to Processing" }));
    expect(handlers.onProcess).toHaveBeenCalledTimes(1);
  });

  it("applies an Edit Selected choice through the overrides + onProcess", () => {
    const handlers = renderItem(
      csvItem({
        status: "review",
        preview: preview([row()]),
        processed: processedResult([{}]),
      }),
      // The Edit dialog's account re-link Select needs an account.
      {
        accounts: [
          {
            id: 5,
            institution: "Navy Federal",
            kind: "savings",
            account_number: "3097190072",
            label: "Membership Savings",
            is_asset: true,
            interest_rate_percent: null,
            lender: "",
            loan_number: "",
            notes: "",
            transaction_count: 0,
            created_at: "2026-01-01T00:00:00Z",
            updated_at: "2026-01-01T00:00:00Z",
          },
        ],
      },
    );
    // Select the row, open the dialog, apply an account re-link.
    const checkboxes = screen.getAllByLabelText(/Select row/);
    fireEvent.click(checkboxes[0] as HTMLElement);
    fireEvent.click(screen.getByRole("button", { name: /Edit selected \(1\)/ }));
    fireEvent.click(screen.getByLabelText("Account to apply"));
    fireEvent.click(screen.getByRole("option", { name: "Membership Savings" }));
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    expect(handlers.onAccountOverride).toHaveBeenCalledWith(2, 5);
    expect(handlers.onProcess).toHaveBeenCalledTimes(1);
  });

  it("renders the duplicate and error rows with their badges", () => {
    renderItemWithProcessed({
      processed: processedResult([
        { duplicate: true },
        { line: 3, errors: ["Line 3: unknown category"] },
      ]),
    });
    expect(screen.getByText("Duplicate")).toBeInTheDocument();
    expect(screen.getByText("Line 3: unknown category")).toBeInTheDocument();
  });
});
