import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ImportsInbox } from "@/components/imports/ImportsInbox";
import { dataRowContaining, firstDataRow } from "@/test/grid";
import { api } from "@/lib/api";
import type { EntryLike } from "@/lib/importQueue";
import type {
  Account,
  Category,
  DocumentDuplicateInfo,
  DocumentPreview,
  ImportCommitResult,
  ImportPreview,
  ImportPreviewRow,
  ImportProcessResult,
  ProcessedRow,
  IncomeSource,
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
    name: "Other Income",
    description: "Other sources of income",
    is_income: true,
    parent_category: null,
    usage_count: 0,
  },
];

/** §12.7zo: the income sources for the review grids' Source column. */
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

/** jsdom's File lacks ``text()`` and ``webkitRelativePath``; stub both. */
function fakeFile(
  path: string,
  contents = "file body",
  overrides: { type?: string; lastModified?: number; size?: number } = {},
): File {
  const file = new File([contents], path.split("/").pop() ?? path, {
    type: overrides.type ?? "text/plain",
  });
  Object.defineProperty(file, "text", {
    value: () => Promise.resolve(contents),
  });
  Object.defineProperty(file, "webkitRelativePath", {
    value: path,
  });
  if (overrides.lastModified !== undefined) {
    Object.defineProperty(file, "lastModified", {
      value: overrides.lastModified,
    });
  }
  if (overrides.size !== undefined) {
    Object.defineProperty(file, "size", { value: overrides.size });
  }
  return file;
}

/** The item card for a path: the queue renders each item inside a Card. */
function itemCard(path: string): HTMLElement {
  const heading = screen.getByText(path);
  const card = heading.closest('[data-slot="card"]');
  if (card === null) throw new Error(`No queue card for ${path}`);
  return card as HTMLElement;
}

/** The FIRST hidden file input (the folder / webkitdirectory picker). */
function fileInput(): HTMLInputElement {
  const inputs = document.querySelectorAll<HTMLInputElement>(
    'input[type="file"]',
  );
  const input = inputs[0];
  if (input === undefined) throw new Error("No folder input rendered");
  return input;
}

/** The SECOND hidden file input (the flat "Select files" picker). */
function filePickerInput(): HTMLInputElement {
  const inputs = document.querySelectorAll<HTMLInputElement>(
    'input[type="file"]',
  );
  const input = inputs[1];
  if (input === undefined) throw new Error("No file-picker input rendered");
  return input;
}

function documentPreview(
  overrides: Partial<DocumentPreview> = {},
): DocumentPreview {
  return {
    kind: "w2",
    filename: "w2.pdf",
    source: "pdf-text-layer",
    page_count: 1,
    duplicate: false,
    duplicate_of: null,
    warnings: [],
    fields: { employer: "ACME", tax_year: 2025 },
    ocr_confidence: null,
    ...overrides,
  };
}

function documentDuplicateInfo(
  overrides: Partial<DocumentDuplicateInfo> = {},
): DocumentDuplicateInfo {
  return {
    kind: "w2",
    fingerprint: "abc123",
    page_count: 1,
    duplicate: false,
    duplicate_of: null,
    ...overrides,
  };
}

function previewRow(
  overrides: Partial<ImportPreviewRow> = {},
): ImportPreviewRow {
  return {
    line: 1,
    date: "2026-01-15",
    description: "Coffee shop",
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

function csvPreview(rows: ImportPreviewRow[]): ImportPreview {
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
    warnings: [],
    total_rows: rows.length,
    valid_rows: rows.filter(
      (row) => row.errors.length === 0 && !row.duplicate,
    ).length,
    duplicate_rows: rows.filter((row) => row.duplicate).length,
    invalid_rows: rows.filter((row) => row.errors.length > 0).length,
    new_category_rows: rows.filter(
      (row) =>
        row.errors.length === 0 &&
        !row.duplicate &&
        row.category_source === "new",
    ).length,
    account_match: null,
  };
}

function csvCommitResult(): ImportCommitResult {
  return {
    imported: 1,
    skipped_duplicates: 0,
    transaction_ids: [1],
    skipped_lines: [],
    batch_id: 4,
  };
}

/** §12.7zzz3: the default bank-statement process plan — ONE clean row at
 *  the statement-level line 2 (the bank pipeline's re-stamp contract) so
 *  the processed table renders and the commit button shows; the per-test
 *  overrides replace it when the plan's rows matter. */
function defaultBankProcessed(): ImportProcessResult {
  return {
    rows: [
      {
        line: 2,
        date: "2026-01-15",
        description: "PUBLIX 1234",
        amount: "-42.10",
        category: "Food & Dining",
        category_source: "fallback",
        bucket: "payment",
        account_id: null,
        account: null,
        source_id: null,
        leg: null,
        leg_partner_line: null,
        duplicate: false,
        errors: [],
      },
    ],
    importable: 1,
    duplicates: 0,
    transfers_created: 0,
    warnings: [],
  };
}

/** §12.7zzz3: the default CSV process plan — one clean row so the Import
 *  button renders enabled (the commit-gate flows process before
 *  committing). */
function defaultCsvProcessed(): ImportProcessResult {
  return {
    rows: [
      {
        line: 1,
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
      },
    ],
    importable: 1,
    duplicates: 0,
    transfers_created: 0,
    warnings: [],
  };
}

/** Route the mocked api.get (categories + accounts + sources) + api.post
 *  responses. */
function stubApi(options: {
  categories?: Category[] | Error;
  accounts?: Account[] | Error;
  sources?: IncomeSource[] | Error;
  /** Preview responses keyed by the posted filename. */
  previews?: Record<string, DocumentPreview | Error>;
  defaultPreview?: DocumentPreview;
  csvPreview?: ImportPreview;
  /** Duplicate-check responses keyed by the posted filename (§12.7zxc). */
  duplicates?: Record<string, DocumentDuplicateInfo>;
  defaultDuplicate?: DocumentDuplicateInfo;
}) {
  vi.mocked(api.get).mockImplementation((path: string) => {
    if (path === "/api/tracker/categories") {
      return options.categories instanceof Error
        ? Promise.reject(options.categories)
        : Promise.resolve(options.categories ?? CATEGORIES);
    }
    if (path === "/api/accounts") {
      return options.accounts instanceof Error
        ? Promise.reject(options.accounts)
        : Promise.resolve({ accounts: options.accounts ?? [] });
    }
    if (path === "/api/incomes/sources") {
      return options.sources instanceof Error
        ? Promise.reject(options.sources)
        : Promise.resolve({ sources: options.sources ?? [] });
    }
    return Promise.resolve([]);
  });
  vi.mocked(api.post).mockImplementation(
    (path: string, body?: unknown): Promise<unknown> => {
      if (path === "/api/documents/duplicate-check") {
        const record = (body ?? {}) as { filename?: string };
        const name = record.filename ?? "";
        return Promise.resolve(
          options.duplicates?.[name] ??
            options.defaultDuplicate ??
            documentDuplicateInfo(),
        );
      }
      if (path === "/api/documents/preview") {
        const record = (body ?? {}) as { filename?: string };
        const name = record.filename ?? "";
        const response =
          options.previews?.[name] ?? options.defaultPreview ?? documentPreview();
        return response instanceof Error
          ? Promise.reject(response)
          : Promise.resolve(response);
      }
      if (path === "/api/imports/preview") {
        return Promise.resolve(
          options.csvPreview ?? csvPreview([previewRow()]),
        );
      }
      // §12.7zzz3: the process-POST default — the commit-gate flows
      // (bank + CSV) send the rows to processing before committing, so
      // every stub needs a plan response (the per-test overrides replace
      // it when the plan's rows matter).
      if (path === "/api/documents/process") {
        return Promise.resolve(defaultBankProcessed());
      }
      if (path === "/api/imports/process") {
        return Promise.resolve(defaultCsvProcessed());
      }
      if (path === "/api/documents/commit") {
        return Promise.resolve({
          status: "committed",
          document_id: 9,
          imported: 1,
          skipped_duplicates: 0,
          batch_id: null,
          batch_ids: [],
          warnings: [],
        });
      }
      if (path === "/api/imports/commit") {
        return Promise.resolve(csvCommitResult());
      }
      return Promise.resolve({});
    },
  );
}

/** Fire the hidden folder input with a list of fake files. */
function selectFiles(files: File[]): void {
  fireEvent.change(fileInput(), { target: { files } });
}

/** Fire the hidden flat-file picker (the "Select files" input). */
function selectFilesOnPicker(files: File[]): void {
  fireEvent.change(filePickerInput(), { target: { files } });
}

function dropFiles(files: File[]): void {
  const zone = screen.getByText(/Drop statement PDFs/).closest("div");
  if (zone === null) throw new Error("No drop zone rendered");
  fireEvent.drop(zone, {
    dataTransfer: {
      items: files.map(() => ({ webkitGetAsEntry: () => null })),
      files,
    },
  });
}

beforeEach(() => {
  vi.clearAllMocks();
});

describe("ImportsInbox — empty state", () => {
  it("shows the empty state before any scan", () => {
    stubApi({});
    render(<ImportsInbox />);
    expect(screen.getByText("Import inbox")).toBeInTheDocument();
    expect(screen.getByText("No files queued")).toBeInTheDocument();
    expect(
      screen.getByText(
        "Select a folder or drop statement PDFs, text files or CSVs here.",
      ),
    ).toBeInTheDocument();
  });
});

describe("ImportsInbox — scanning + document auto-preview", () => {
  it("queues a document and auto-previews it without the kind field", async () => {
    stubApi({});
    render(<ImportsInbox />);
    selectFiles([fakeFile("statements/w2.txt", "w2 text")]);
    await waitFor(() => {
      expect(screen.getByText("statements/w2.txt")).toBeInTheDocument();
    });
    await waitFor(() => {
      expect(api.post).toHaveBeenCalledWith(
        "/api/documents/preview",
        expect.objectContaining({
          filename: "w2.txt",
          content_type: "text/plain",
          text: "w2 text",
        }),
      );
    });
    // The kind is omitted so the backend sniffs it.
    const previewBody = vi
      .mocked(api.post)
      .mock.calls.find(([path]) => path === "/api/documents/preview")?.[1] as
      | Record<string, unknown>
      | undefined;
    expect(previewBody?.["kind"]).toBeUndefined();
    // The scan summary reports the queued file.
    expect(screen.getByText(/1 file queued/)).toBeInTheDocument();
  });

  it("processes documents sequentially (one preview in flight at a time)", async () => {
    const first = deferred();
    const second = deferred();
    stubApi({
      previews: {
        "a.pdf": first.promise as unknown as DocumentPreview,
        "b.pdf": second.promise as unknown as DocumentPreview,
      },
    });
    render(<ImportsInbox />);
    selectFiles([
      fakeFile("a.pdf", "a text", { lastModified: 1 }),
      fakeFile("b.pdf", "b text", { lastModified: 2 }),
    ]);
    await waitFor(() => {
      const previewCalls = vi
        .mocked(api.post)
        .mock.calls.filter(([path]) => path === "/api/documents/preview");
      expect(previewCalls.length).toBeGreaterThanOrEqual(1);
    });
    // Only the first file is previewing while its request is pending.
    const previewCalls = vi
      .mocked(api.post)
      .mock.calls.filter(([path]) => path === "/api/documents/preview");
    expect(previewCalls).toHaveLength(1);
    first.resolve(documentPreview({ filename: "a.pdf" }));
    await waitFor(() => {
      const done = vi
        .mocked(api.post)
        .mock.calls.filter(([path]) => path === "/api/documents/preview");
      expect(done.length).toBeGreaterThanOrEqual(2);
    });
  });

  it("re-previews with the explicit kind when the user overrides it", async () => {
    stubApi({ defaultPreview: documentPreview() });
    render(<ImportsInbox />);
    selectFiles([fakeFile("statements/mystery.txt", "mystery text")]);
    await waitFor(() => {
      expect(screen.getByText("statements/mystery.txt")).toBeInTheDocument();
    });
    await waitFor(() => {
      expect(
        vi
          .mocked(api.post)
          .mock.calls.filter(([path]) => path === "/api/documents/preview"),
      ).toHaveLength(1);
    });
    // Override the sniffed kind: the re-preview chain re-checks duplicates
    // first (§12.7zxc), then previews WITH the explicit kind.
    fireEvent.click(screen.getByRole("combobox", { name: /document type/i }));
    fireEvent.click(screen.getByText("Mortgage statement"));
    await waitFor(() => {
      const checkCalls = vi
        .mocked(api.post)
        .mock.calls.filter(([path]) => path === "/api/documents/duplicate-check");
      expect(checkCalls).toHaveLength(2);
      const bodies = vi
        .mocked(api.post)
        .mock.calls.filter(([path]) => path === "/api/documents/preview")
        .map(([, body]) => body as Record<string, unknown>);
      expect(bodies).toHaveLength(2);
      expect(bodies[1]!["kind"]).toBe("mortgage");
      expect(bodies[1]!["filename"]).toBe("mystery.txt");
    });
  });

  it("falls back to a retryable error item when the preview fails", async () => {
    stubApi({
      previews: { "bad.pdf": new Error("Extraction failed: LLM down.") },
    });
    render(<ImportsInbox />);
    selectFiles([fakeFile("bad.pdf")]);
    await waitFor(() => {
      expect(screen.getByText("Preview failed")).toBeInTheDocument();
    });
    expect(screen.getByText("Extraction failed: LLM down.")).toBeInTheDocument();
  });
});

describe("ImportsInbox — duplicate check before extraction (§12.7zxc)", () => {
  it("posts the duplicate check before the preview", async () => {
    stubApi({});
    render(<ImportsInbox />);
    selectFiles([fakeFile("statements/w2.txt", "w2 text")]);
    await waitFor(() => {
      const checkCalls = vi
        .mocked(api.post)
        .mock.calls.filter(([path]) => path === "/api/documents/duplicate-check");
      expect(checkCalls).toHaveLength(1);
      expect(checkCalls[0]?.[1]).toMatchObject({ filename: "w2.txt" });
    });
    // The check sniffs the kind: the request carries no explicit kind.
    const checkBody = vi
      .mocked(api.post)
      .mock.calls.find(([path]) => path === "/api/documents/duplicate-check")
      ?. [1] as Record<string, unknown> | undefined;
    expect(checkBody?.["kind"]).toBeUndefined();
    // A clean check flows straight into the preview.
    await waitFor(() => {
      const previewCalls = vi
        .mocked(api.post)
        .mock.calls.filter(([path]) => path === "/api/documents/preview");
      expect(previewCalls).toHaveLength(1);
    });
  });

  it("a duplicate parks the item with the ask — no preview POST yet", async () => {
    stubApi({
      duplicates: {
        "w2.txt": documentDuplicateInfo({
          duplicate: true,
          duplicate_of: "w2-2024.txt",
        }),
      },
    });
    render(<ImportsInbox />);
    selectFiles([fakeFile("statements/w2.txt", "w2 text")]);
    // The ask renders in the checking state (the extraction unspent).
    const card = await within(itemCard("statements/w2.txt")).findByText(
      "Duplicate document",
    );
    expect(card).toBeInTheDocument();
    expect(
      screen.getByText(/Extract anyway\?/),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/matches previously imported "w2-2024.txt"/),
    ).toBeInTheDocument();
    // The preview has NOT been posted — the extraction stays unspent until
    // "Keep & extract".
    const previewCalls = vi
      .mocked(api.post)
      .mock.calls.filter(([path]) => path === "/api/documents/preview");
    expect(previewCalls).toHaveLength(0);
  });

  it("Keep & extract starts the extraction from the ask", async () => {
    stubApi({
      duplicates: {
        "w2.txt": documentDuplicateInfo({
          duplicate: true,
          duplicate_of: "w2-2024.txt",
        }),
      },
    });
    render(<ImportsInbox />);
    selectFiles([fakeFile("statements/w2.txt", "w2 text")]);
    await within(itemCard("statements/w2.txt")).findByText("Duplicate document");
    fireEvent.click(
      within(itemCard("statements/w2.txt")).getByRole("button", {
        name: /Keep & extract/,
      }),
    );
    // The preview posts now (the item carries the sniffed kind).
    await waitFor(() => {
      const previewCalls = vi
        .mocked(api.post)
        .mock.calls.filter(([path]) => path === "/api/documents/preview");
      expect(previewCalls).toHaveLength(1);
      expect(previewCalls[0]?.[1]).toMatchObject({ filename: "w2.txt" });
    });
    // The ask is gone; the review body renders.
    await waitFor(() => {
      expect(
        within(itemCard("statements/w2.txt")).queryByText("Duplicate document"),
      ).toBeNull();
    });
  });

  it("Discard drops the item without ever previewing it", async () => {
    stubApi({
      duplicates: {
        "w2.txt": documentDuplicateInfo({
          duplicate: true,
          duplicate_of: "w2-2024.txt",
        }),
      },
    });
    render(<ImportsInbox />);
    selectFiles([fakeFile("statements/w2.txt", "w2 text")]);
    await within(itemCard("statements/w2.txt")).findByText("Duplicate document");
    fireEvent.click(
      within(itemCard("statements/w2.txt")).getByRole("button", {
        name: /Discard/,
      }),
    );
    // The item leaves the queue; the preview never posts.
    await waitFor(() => {
      expect(screen.queryByText("statements/w2.txt")).toBeNull();
    });
    const previewCalls = vi
      .mocked(api.post)
      .mock.calls.filter(([path]) => path === "/api/documents/preview");
    expect(previewCalls).toHaveLength(0);
  });

  it("a duplicate-check failure falls back to the retryable error item", async () => {
    stubApi({});
    // The check rejects (the preview mock is irrelevant — it never posts).
    vi.mocked(api.post).mockImplementation((path: string): Promise<unknown> => {
      if (path === "/api/documents/duplicate-check") {
        return Promise.reject(new Error("Check failed: LLM down."));
      }
      return Promise.resolve({});
    });
    render(<ImportsInbox />);
    selectFiles([fakeFile("bad.txt")]);
    await waitFor(() => {
      expect(screen.getByText("Preview failed")).toBeInTheDocument();
    });
    expect(screen.getByText("Check failed: LLM down.")).toBeInTheDocument();
  });
});

describe("ImportsInbox — CSV items wait for account + Preview", () => {
  it("does not auto-preview CSVs; Preview posts the account", async () => {
    stubApi({});
    render(<ImportsInbox />);
    selectFiles([fakeFile("exports/capital-one-2026.csv", "date,amount\n2026-01-15,-4.50")]);
    await waitFor(() => {
      expect(screen.getByText("exports/capital-one-2026.csv")).toBeInTheDocument();
    });
    // The account is pre-filled from the filename stem; no preview yet.
    const accountInput = await screen.findByLabelText("Account");
    expect(accountInput).toHaveValue("capital-one-2026");
    const importPreviews = vi
      .mocked(api.post)
      .mock.calls.filter(([path]) => path === "/api/imports/preview");
    expect(importPreviews).toHaveLength(0);
    // Click the item's Preview button (scoped to its card).
    const previewButton = within(itemCard("exports/capital-one-2026.csv")).getByRole(
      "button",
      { name: /^Preview$/i },
    );
    fireEvent.click(previewButton);
    await waitFor(() => {
      expect(api.post).toHaveBeenCalledWith("/api/imports/preview", {
        csv_text: expect.stringContaining("2026-01-15"),
        account: "capital-one-2026",
      });
    });
  });
});

describe("ImportsInbox — bank statement commit payload", () => {
  it("posts the preview's rows inside the commit fields", async () => {
    const rows = [
      {
        date: "2025-12-15",
        description: "Transfer From Shares",
        amount: "6087.02",
        running_balance: "6087.02",
        account: "EveryDay Checking - 7077096985",
      },
      {
        date: "2025-12-15",
        description: "Deposit",
        amount: "3519.08",
        running_balance: "14379.66",
        account: "Membership Savings - 3097190072",
      },
    ];
    const bankPreview = documentPreview({
      kind: "bank_statement",
      filename: "2026-01-11_STMSSCM.txt",
      fields: {
        account: "Navy Federal Checking + Savings",
        rows,
        rows_status: [
          { duplicate: false, errors: [] },
          { duplicate: false, errors: [] },
        ],
      },
    });
    stubApi({ defaultPreview: bankPreview });
    render(<ImportsInbox />);
    selectFiles([fakeFile("2026-01-11_STMSSCM.txt", "statement text")]);
    // §12.7zzz3: the Commit gate — a bank statement commits ONLY from the
    // processed table, so the flow sends the rows to processing first.
    const process = await screen.findByRole("button", {
      name: "Send to Processing",
    });
    fireEvent.click(process);
    const commit = await screen.findByRole("button", { name: /^Commit$/i });
    fireEvent.click(commit);
    await waitFor(() => {
      const commits = vi
        .mocked(api.post)
        .mock.calls.filter(([path]) => path === "/api/documents/commit");
      expect(commits).toHaveLength(1);
    });
    const commitBody = vi
      .mocked(api.post)
      .mock.calls.find(([path]) => path === "/api/documents/commit")?.[1] as {
        kind?: string;
        fields?: { account?: string; rows?: unknown };
      };
    expect(commitBody["kind"]).toBe("bank_statement");
    expect(commitBody["fields"]?.["account"]).toBe(
      "Navy Federal Checking + Savings",
    );
    // Regression: the bank commit must carry the rows — sending only the
    // account made the backend import nothing ("No transaction rows...").
    expect(commitBody["fields"]?.["rows"]).toEqual(rows);
  });

  it("carries a per-row category override inside the commit rows (§12.7v)", async () => {
    const rows = [
      {
        date: "2026-01-15",
        description: "PUBLIX 1234",
        amount: "-42.10",
      },
      {
        date: "2026-01-16",
        description: "DILLARDS",
        amount: "-88.00",
      },
    ];
    const bankPreview = documentPreview({
      kind: "bank_statement",
      filename: "boa.txt",
      fields: {
        account: "BOA Checking 3340 2895 5110",
        rows,
        rows_status: [
          {
            duplicate: false,
            errors: [],
            // §12.7zw-next: the bridge derives the category — the grid cell
            // shows the suggestion (this fixture: Groceries) instead of the
            // retired "— suggested —" placeholder.
            category: "Groceries",
            category_source: "fallback",
          },
          { duplicate: false, errors: [] },
        ],
      },
    });
    stubApi({ defaultPreview: bankPreview });
    render(<ImportsInbox />);
    selectFiles([fakeFile("boa.txt", "statement text")]);
    // §12.7zn: the rows grid's Category column is an in-cell dropdown —
    // click the PUBLIX row's Category cell to open its editor.
    await waitFor(
      () => {
        expect(screen.getByText("PUBLIX 1234")).toBeInTheDocument();
      },
      { timeout: 4000 },
    );
    const publixRow = dataRowContaining("PUBLIX");
    // §12.7zzz15: the staged bank grid hides the Category column — the
    // row-end Edit dialog is the category fix path; the saved override
    // rides the commit rows.
    fireEvent.click(
      within(publixRow).getByRole("button", { name: "Edit" }),
    );
    fireEvent.click(screen.getByLabelText("Category for this row"));
    fireEvent.click(screen.getByRole("option", { name: "Food & Dining" }));
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    // §12.7zzz3: the Commit gate — the staged table's edits land first,
    // then the rows go to processing and the commit renders.
    fireEvent.click(
      screen.getByRole("button", { name: "Send to Processing" }),
    );
    const processedCommit = await screen.findByRole("button", {
      name: /^Commit$/i,
    });
    fireEvent.click(processedCommit);
    await waitFor(() => {
      const commits = vi
        .mocked(api.post)
        .mock.calls.filter(([path]) => path === "/api/documents/commit");
      expect(commits).toHaveLength(1);
    });
    const commitBody = vi
      .mocked(api.post)
      .mock.calls.find(([path]) => path === "/api/documents/commit")?.[1] as {
        fields?: { rows?: Record<string, unknown>[] };
      };
    expect(commitBody["fields"]?.["rows"]).toEqual([
      {
        date: "2026-01-15",
        description: "PUBLIX 1234",
        amount: "-42.10",
        category: "Food & Dining",
        // §12.7zzz16: the edit dialogs' bucket override rides the commit
        // row — untouched here, it patches the explicit "keep" (null =
        // the derive stage's sign/kind derivation applies).
        bucket: null,
      },
      { date: "2026-01-16", description: "DILLARDS", amount: "-88.00" },
    ]);
  });

  it("carries a per-row source override inside the commit rows (§12.7zo)", async () => {
    const rows = [
      {
        date: "2026-01-15",
        description: "ACME PAYROLL",
        amount: "3200.00",
      },
      {
        date: "2026-01-16",
        description: "PUBLIX 1234",
        amount: "-42.10",
      },
    ];
    const bankPreview = documentPreview({
      kind: "bank_statement",
      filename: "boa-source.txt",
      fields: {
        account: "BOA Checking 3340 2895 5110",
        rows,
        rows_status: [
          { duplicate: false, errors: [] },
          { duplicate: false, errors: [] },
        ],
      },
    });
    stubApi({ defaultPreview: bankPreview, sources: SOURCES });
    render(<ImportsInbox />);
    selectFiles([fakeFile("boa-source.txt", "statement text")]);
    await waitFor(
      () => {
        expect(screen.getByText("ACME PAYROLL")).toBeInTheDocument();
      },
      { timeout: 4000 },
    );
    // The rows grid's Source column is an in-cell dropdown — click the
    // payroll row's Source cell to open its editor (§12.7zzz15: the
    // Category column left the staged grid — Source is index 5:
    // 0 = checkbox, 1 = Date, 2 = Description, 3 = Account,
    // 4 = Amount, 5 = Source).
    const payrollRow = dataRowContaining("ACME PAYROLL");
    const sourceCell = within(payrollRow).getAllByRole("cell")[5] as HTMLElement;
    // §12.7zw-next: the double-click opens the in-place editor (the pencil
    // retired).
    fireEvent.doubleClick(sourceCell);
    fireEvent.click(screen.getByLabelText("Edit Source"));
    fireEvent.click(screen.getByText("ACME ROBOTICS"));
    // §12.7zzz3: the Commit gate — the staged table's edits land first,
    // then the rows go to processing and the commit renders.
    fireEvent.click(
      screen.getByRole("button", { name: "Send to Processing" }),
    );
    const processedCommit = await screen.findByRole("button", {
      name: /^Commit$/i,
    });
    fireEvent.click(processedCommit);
    await waitFor(() => {
      const commits = vi
        .mocked(api.post)
        .mock.calls.filter(([path]) => path === "/api/documents/commit");
      expect(commits).toHaveLength(1);
    });
    const commitBody = vi
      .mocked(api.post)
      .mock.calls.find(([path]) => path === "/api/documents/commit")?.[1] as {
        fields?: { rows?: Record<string, unknown>[] };
      };
    expect(commitBody["fields"]?.["rows"]).toEqual([
      {
        date: "2026-01-15",
        description: "ACME PAYROLL",
        amount: "3200.00",
        source_id: 7,
      },
      { date: "2026-01-16", description: "PUBLIX 1234", amount: "-42.10" },
    ]);
  });
});

describe("ImportsInbox — CSV source selection carries into the commit (§12.7zo)", () => {
  it("posts the review-selected source_id on the commit rows", async () => {
    stubApi({
      sources: SOURCES,
      csvPreview: csvPreview([
        previewRow({ description: "ACME PAYROLL", amount: "3200.00" }),
      ]),
    });
    render(<ImportsInbox />);
    selectFiles([fakeFile("exports/capital-one-2026.csv", "date,amount")]);
    await waitFor(() => {
      expect(screen.getByText("exports/capital-one-2026.csv")).toBeInTheDocument();
    });
    fireEvent.click(
      within(itemCard("exports/capital-one-2026.csv")).getByRole("button", {
        name: /^Preview$/i,
      }),
    );
    await waitFor(
      () => {
        expect(screen.getByText("ACME PAYROLL")).toBeInTheDocument();
      },
      { timeout: 4000 },
    );
    // The rows grid's Source column is an in-cell dropdown — click the row's
    // Source cell (§12.7zzz15: the Category column left the staged grid —
    // 0 = checkbox, 1 = Line, 2 = Date, 3 = Description, 4 = Amount,
    // 5 = Source) to open its editor.
    const dataRow = firstDataRow();
    const sourceCell = within(dataRow).getAllByRole("cell")[5] as HTMLElement;
    // §12.7zw-next: the double-click opens the in-place editor (the pencil
    // retired).
    fireEvent.doubleClick(sourceCell);
    fireEvent.click(screen.getByLabelText("Edit Source"));
    fireEvent.click(screen.getByText("ACME ROBOTICS"));
    // §12.7zzz3: the Commit gate — the CSV commits ONLY from the processed
    // table, so the flow sends the rows to processing first.
    fireEvent.click(
      within(itemCard("exports/capital-one-2026.csv")).getByRole("button", {
        name: "Send to Processing",
      }),
    );
    const commit = await within(itemCard("exports/capital-one-2026.csv")).findByRole(
      "button",
      { name: /^Import \d+ transaction/i },
    );
    fireEvent.click(commit);
    await waitFor(() => {
      const commits = vi
        .mocked(api.post)
        .mock.calls.filter(([path]) => path === "/api/imports/commit");
      expect(commits).toHaveLength(1);
    });
    const commitBody = vi
      .mocked(api.post)
      .mock.calls.find(([path]) => path === "/api/imports/commit")?.[1] as {
        rows?: Record<string, unknown>[];
      };
    expect(commitBody["rows"]).toEqual([
      {
        line: 1,
        date: "2026-01-15",
        description: "ACME PAYROLL",
        amount: "3200.00",
        category: "Food & Dining",
        source_id: 7,
      },
    ]);
  });
});

describe("ImportsInbox — commit all clean", () => {
  it("commits only the clean items, with unedited preview fields", async () => {
    stubApi({
      defaultPreview: documentPreview({
        kind: "w2",
        fields: { employer: "ACME", tax_year: 2025 },
        warnings: [],
      }),
    });
    render(<ImportsInbox />);
    selectFiles([fakeFile("w2.txt")]);
    await waitFor(() => {
      expect(screen.getByLabelText("Employer")).toBeInTheDocument();
    });
    const commitAll = screen.getByRole("button", {
      name: /^Commit all clean/i,
    });
    expect(commitAll).toBeEnabled();
    fireEvent.click(commitAll);
    await waitFor(() => {
      const commits = vi
        .mocked(api.post)
        .mock.calls.filter(([path]) => path === "/api/documents/commit");
      expect(commits).toHaveLength(1);
    });
    const commitBody = vi
      .mocked(api.post)
      .mock.calls.find(([path]) => path === "/api/documents/commit")?.[1] as {
        kind?: string;
        fields?: Record<string, unknown>;
      };
    expect(commitBody["kind"]).toBe("w2");
    expect(commitBody["fields"]?.["employer"]).toBe("ACME");
    expect(commitBody["fields"]?.["tax_year"]).toBe(2025);
  });

  it("excludes flagged (duplicate/warning) documents", async () => {
    stubApi({
      defaultPreview: documentPreview({
        warnings: ["Low OCR confidence on a page."],
      }),
    });
    render(<ImportsInbox />);
    selectFiles([fakeFile("w2.txt")]);
    await waitFor(() => {
      expect(screen.getByText("Preview warnings")).toBeInTheDocument();
    });
    expect(
      screen.getByRole("button", { name: /^Commit all clean/i }),
    ).toBeDisabled();
    const commits = vi
      .mocked(api.post)
      .mock.calls.filter(([path]) => path === "/api/documents/commit");
    expect(commits).toHaveLength(0);
  });
});

describe("ImportsInbox — merge on rescan", () => {
  it("keeps existing items untouched and queues only new files", async () => {
    stubApi({});
    render(<ImportsInbox />);
    selectFiles([fakeFile("w2.txt", "w2 text", { lastModified: 1000 })]);
    await waitFor(() => {
      expect(screen.getByText("w2.txt")).toBeInTheDocument();
    });
    vi.mocked(api.post).mockClear();
    // Re-scan the SAME file (same key) plus a new one.
    selectFiles([
      fakeFile("w2.txt", "w2 text", { lastModified: 1000 }),
      fakeFile("alt.txt", "alt text", { lastModified: 2000 }),
    ]);
    await waitFor(() => {
      expect(screen.getByText("alt.txt")).toBeInTheDocument();
    });
    // Only the new file previews again — the existing item is untouched.
    // The item renders in `previewing` state BEFORE the preview POST is
    // issued, so await the call itself instead of asserting right after the
    // first render (a full-suite run is slow enough to lose that race).
    await waitFor(() => {
      const previewCalls = vi
        .mocked(api.post)
        .mock.calls.filter(([path]) => path === "/api/documents/preview");
      expect(previewCalls).toHaveLength(1);
      expect(previewCalls[0]?.[1]).toMatchObject({ filename: "alt.txt" });
    });
    expect(screen.getByText(/Scan complete/)).toBeInTheDocument();
  });
});

describe("ImportsInbox — remove + clear", () => {
  it("removes a single item", async () => {
    stubApi({});
    render(<ImportsInbox />);
    selectFiles([fakeFile("w2.txt")]);
    await waitFor(() => {
      expect(screen.getByText("w2.txt")).toBeInTheDocument();
    });
    fireEvent.click(
      within(itemCard("w2.txt")).getByRole("button", { name: /Remove/i }),
    );
    expect(screen.queryByText("w2.txt")).not.toBeInTheDocument();
    expect(screen.getByText("No files queued")).toBeInTheDocument();
  });

  it("clears the whole queue", async () => {
    stubApi({});
    render(<ImportsInbox />);
    selectFiles([fakeFile("w2.txt")]);
    await waitFor(() => {
      expect(screen.getByText("w2.txt")).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("button", { name: /Clear queue/i }));
    expect(screen.getByText("No files queued")).toBeInTheDocument();
    expect(screen.queryByText("w2.txt")).not.toBeInTheDocument();
  });

  it("a committed item leaves the queue after the linger (§12.7zk)", async () => {
    stubApi({
      defaultPreview: documentPreview({
        kind: "w2",
        fields: { employer: "ACME", tax_year: 2025 },
        warnings: [],
      }),
    });
    render(<ImportsInbox />);
    selectFiles([fakeFile("w2.txt")]);
    const commitButton = await screen.findByRole("button", { name: /^Commit$/i });
    fireEvent.click(commitButton);
    // The Committed card appears (the confirmation panel stays reachable).
    await waitFor(() => {
      expect(
        screen.getByText((content) =>
          content.startsWith("Saved to tax documents."),
        ),
      ).toBeInTheDocument();
    });
    expect(screen.getByText("w2.txt")).toBeInTheDocument();
    // After the linger the item exits the queue.
    await waitFor(
      () => {
        expect(screen.queryByText("w2.txt")).not.toBeInTheDocument();
      },
      { timeout: 4000 },
    );
  });

  it("a committed CSV item leaves the queue after the linger (§12.7zk)", async () => {
    stubApi({});
    render(<ImportsInbox />);
    selectFiles([fakeFile("jan.csv")]);
    await waitFor(() => {
      expect(screen.getByText("jan.csv")).toBeInTheDocument();
    });
    // The CSV item waits for the explicit Preview button.
    fireEvent.click(screen.getByRole("button", { name: /Preview/i }));
    // §12.7zzz3: the Commit gate — the CSV commits ONLY from the processed
    // table, so the flow sends the rows to processing first.
    const processButton = await screen.findByRole("button", {
      name: "Send to Processing",
    });
    fireEvent.click(processButton);
    const importButton = await screen.findByRole("button", { name: /Import/i });
    fireEvent.click(importButton);
    await waitFor(() => {
      expect(screen.getByText("jan.csv")).toBeInTheDocument();
    });
    await waitFor(
      () => {
        expect(screen.queryByText("jan.csv")).not.toBeInTheDocument();
      },
      { timeout: 4000 },
    );
  });
});

describe("ImportsInbox — file picker input", () => {
  it("queues files picked through the flat 'Select files' input by bare name", async () => {
    stubApi({});
    render(<ImportsInbox />);
    // The button row exposes both pickers; click the files one and assert
    // it routes to the SECOND hidden input (index 1, no webkitdirectory).
    fireEvent.click(screen.getByRole("button", { name: /Select files/i }));
    expect(filePickerInput().getAttribute("aria-label")).toBe(
      "Files to import",
    );
    expect(fileInput().hasAttribute("webkitdirectory")).toBe(true);
    expect(filePickerInput().hasAttribute("webkitdirectory")).toBe(false);

    const picked = new File(["picked text"], "picked.txt", {
      type: "text/plain",
    });
    Object.defineProperty(picked, "text", {
      value: () => Promise.resolve("picked text"),
    });
    // A flat pick has no webkitRelativePath — the handler falls back to the
    // bare name.
    Object.defineProperty(picked, "webkitRelativePath", { value: "" });
    selectFilesOnPicker([picked]);
    await waitFor(() => {
      expect(screen.getByText("picked.txt")).toBeInTheDocument();
    });
    await waitFor(() => {
      expect(api.post).toHaveBeenCalledWith(
        "/api/documents/preview",
        expect.objectContaining({ filename: "picked.txt" }),
      );
    });
  });
});

describe("ImportsInbox — drag and drop", () => {
  it("queues dropped files via the files fallback", async () => {
    stubApi({});
    render(<ImportsInbox />);
    dropFiles([fakeFile("dropped.txt", "dropped text")]);
    await waitFor(() => {
      expect(screen.getByText("dropped.txt")).toBeInTheDocument();
    });
    await waitFor(() => {
      expect(api.post).toHaveBeenCalledWith(
        "/api/documents/preview",
        expect.objectContaining({ filename: "dropped.txt" }),
      );
    });
  });

  it("walks a dropped folder entry recursively via webkitGetAsEntry", async () => {
    stubApi({});
    render(<ImportsInbox />);
    const inner = fakeFileEntry("inner.txt", "inner text");
    const directory = fakeDirectoryEntry("dropped", [inner]);
    const zone = screen.getByText(/Drop statement PDFs/).closest("div");
    if (zone === null) throw new Error("No drop zone rendered");
    fireEvent.drop(zone, {
      dataTransfer: {
        items: [{ webkitGetAsEntry: () => directory }],
        files: [],
      },
    });
    // The walk prefixes each child with the directory name.
    await waitFor(() => {
      expect(screen.getByText("dropped/inner.txt")).toBeInTheDocument();
    });
    await waitFor(() => {
      expect(api.post).toHaveBeenCalledWith(
        "/api/documents/preview",
        expect.objectContaining({ filename: "inner.txt" }),
      );
    });
  });

  it("shows the empty-scan hint when a scan finds nothing importable", async () => {
    stubApi({});
    render(<ImportsInbox />);
    dropFiles([fakeFile("screenshot.png", "pixels", { type: "image/png" })]);
    await waitFor(() => {
      expect(
        screen.getByText(
          "No importable files found — statement PDFs, .txt and .csv only.",
        ),
      ).toBeInTheDocument();
    });
    expect(screen.getByText("No files queued")).toBeInTheDocument();
  });
});

/* ------------------------------ drop-entry fakes --------------------------- */

/** A `webkitGetAsEntry`-shaped FILE entry (jsdom File stubbed for the walk). */
function fakeFileEntry(name: string, contents: string): EntryLike {
  const file = fakeFile(name, contents);
  return {
    isFile: true,
    isDirectory: false,
    name,
    file: (success) => success(file),
  };
}

/** A `webkitGetAsEntry`-shaped DIRECTORY entry (one chunk then empty). */
function fakeDirectoryEntry(name: string, children: EntryLike[]): EntryLike {
  let handedOut = false;
  return {
    isFile: false,
    isDirectory: true,
    name,
    createReader: () => ({
      readEntries: (cb) => {
        if (!handedOut) {
          handedOut = true;
          cb([...children]);
          return;
        }
        cb([]);
      },
    }),
  };
}

describe("ImportsInbox — categories error state", () => {
  it("shows the inline error alert with retry when categories fail", async () => {
    stubApi({ categories: new Error("Could not load categories.") });
    render(<ImportsInbox />);
    await waitFor(() => {
      expect(screen.getByText("Could not load categories")).toBeInTheDocument();
    });
    expect(screen.getByRole("button", { name: /Retry/i })).toBeInTheDocument();
    // Document queueing still works — the categories only feed CSV selects.
    expect(screen.getByText("No files queued")).toBeInTheDocument();
  });
});

describe("ImportsInbox — create-category refresh", () => {
  it("refetches /api/tracker/categories after a category is created", async () => {
    stubApi({
      csvPreview: csvPreview([
        previewRow({
          category: "Merchandise",
          category_source: "new",
          bank_category: "Merchandise",
    bucket: null,
    leg: null,
    leg_partner_line: null,
    source_id: null,
        }),
      ]),
    });
    render(<ImportsInbox />);
    selectFiles([fakeFile("exports/capital-one-2026.csv", "date,amount")]);
    await waitFor(() => {
      expect(screen.getByText("exports/capital-one-2026.csv")).toBeInTheDocument();
    });
    fireEvent.click(
      within(itemCard("exports/capital-one-2026.csv")).getByRole("button", {
        name: /^Preview$/i,
      }),
    );
    await waitFor(() => {
      expect(
        screen.getByRole("button", { name: "Create category" }),
      ).toBeInTheDocument();
    });
    const before = vi
      .mocked(api.get)
      .mock.calls.filter(([path]) => path === "/api/tracker/categories").length;
    fireEvent.click(screen.getByRole("button", { name: "Create category" }));
    await waitFor(() => {
      expect(api.post).toHaveBeenCalledWith("/api/tracker/categories", {
        name: "Merchandise",
        description: "",
        is_income: false,
      });
    });
    // The create refetches the parent's category list (StrictMode inflates
    // the initial GET count, hence >=).
    await waitFor(() => {
      const after = vi
        .mocked(api.get)
        .mock.calls.filter(([path]) => path === "/api/tracker/categories").length;
      expect(after).toBeGreaterThan(before);
    });
  });
});

// ---------------------------------------------------------------------------
// §12.7zp: the process-POST wiring (Send to Processing on both pipelines)
// ---------------------------------------------------------------------------

describe("ImportsInbox — CSV processing (§12.7zp)", () => {
  function processedResult(
    rows: Partial<ProcessedRow>[] = [],
  ): ImportProcessResult {
    return {
      rows: rows.map((row, index) => ({
        // The CSV backend plan rows carry the INPUT's preview line (1-based,
        // same numbering the preview grid uses) — the Edit-Selected dialog's
        // override maps key by that line. (The bank pipeline re-stamps to
        // statement-level line 2 for row 0; its fixture sets it inline.)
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
    };
  }

  it("posts the reviewed rows to /api/imports/process and renders the plan", async () => {
    stubApi({
      csvPreview: csvPreview([previewRow()]),
    });
    // The process route returns a plan with one resolved row.
    const processResponse = processedResult([{}]);
    vi.mocked(api.post).mockImplementation((path: string): Promise<unknown> => {
      if (path === "/api/imports/preview") {
        return Promise.resolve(csvPreview([previewRow()]));
      }
      if (path === "/api/imports/process") {
        return Promise.resolve(processResponse);
      }
      return Promise.resolve({});
    });
    render(<ImportsInbox />);
    selectFiles([fakeFile("exports/capital-one-2026.csv", "date,amount")]);
    await waitFor(() => {
      expect(screen.getByText("exports/capital-one-2026.csv")).toBeInTheDocument();
    });
    fireEvent.click(
      within(itemCard("exports/capital-one-2026.csv")).getByRole("button", {
        name: /^Preview$/i,
      }),
    );
    await waitFor(() => {
      expect(screen.getByText("Coffee shop")).toBeInTheDocument();
    });
    // Send to Processing → the POST → the processed grid replaces the preview.
    fireEvent.click(
      within(itemCard("exports/capital-one-2026.csv")).getByRole("button", {
        name: "Send to Processing",
      }),
    );
    await waitFor(() => {
      expect(
        vi
          .mocked(api.post)
          .mock.calls.some(([path]) => path === "/api/imports/process"),
      ).toBe(true);
    });
    await waitFor(() => {
      expect(
        within(itemCard("exports/capital-one-2026.csv")).getByText(/Processed review/),
      ).toBeInTheDocument();
    });
    const processBody = vi
      .mocked(api.post)
      .mock.calls.find(([path]) => path === "/api/imports/process")?.[1] as {
        rows?: Record<string, unknown>[];
        account?: string;
      };
    expect(processBody["account"]).toBe("capital-one-2026");
    expect(processBody["rows"]).toEqual([
      {
        line: 1,
        date: "2026-01-15",
        description: "Coffee shop",
        amount: "-4.50",
        category: "Food & Dining",
        category_source: "bank",
        source_id: null,
        account_id: null,
        leg: null,
        bucket: null,
      },
    ]);
  });

  it("carries the account re-link into the process POST (§12.7zp)", async () => {
    const account: Account = {
      id: 11,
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
    };
    stubApi({
      csvPreview: csvPreview([previewRow()]),
      accounts: [account],
    });
    vi.mocked(api.post).mockImplementation((path: string): Promise<unknown> => {
      if (path === "/api/imports/preview") {
        return Promise.resolve(csvPreview([previewRow()]));
      }
      if (path === "/api/imports/process") {
        return Promise.resolve(processedResult([{}]));
      }
      return Promise.resolve({});
    });
    render(<ImportsInbox />);
    selectFiles([fakeFile("exports/capital-one-2026.csv", "date,amount")]);
    await waitFor(() => {
      expect(screen.getByText("exports/capital-one-2026.csv")).toBeInTheDocument();
    });
    fireEvent.click(
      within(itemCard("exports/capital-one-2026.csv")).getByRole("button", {
        name: /^Preview$/i,
      }),
    );
    await waitFor(() => {
      expect(screen.getByText("Coffee shop")).toBeInTheDocument();
    });
    fireEvent.click(
      within(itemCard("exports/capital-one-2026.csv")).getByRole("button", {
        name: "Send to Processing",
      }),
    );
    await waitFor(() => {
      expect(
        vi
          .mocked(api.post)
          .mock.calls.some(([path]) => path === "/api/imports/process"),
      ).toBe(true);
    });
    // Open the Edit Selected dialog and re-link the row to account 11.
    const checkboxes = screen.getAllByLabelText(/Select row/);
    fireEvent.click(checkboxes[0] as HTMLElement);
    fireEvent.click(screen.getByRole("button", { name: /Edit selected \(1\)/ }));
    fireEvent.click(screen.getByLabelText("Account to apply"));
    fireEvent.click(screen.getByRole("option", { name: "NFCU EveryDay Checking" }));
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    // The dialog routes the override + re-runs the process POST; the second
    // POST carries the account_id re-link.
    await waitFor(() => {
      const processes = vi
        .mocked(api.post)
        .mock.calls.filter(([path]) => path === "/api/imports/process");
      expect(processes.length).toBeGreaterThanOrEqual(2);
    });
    const lastBody = vi
      .mocked(api.post)
      .mock.calls.filter(([path]) => path === "/api/imports/process")
      .pop()
      ?. [1] as { rows?: Record<string, unknown>[] };
    expect(lastBody["rows"]).toEqual([
      {
        line: 1,
        date: "2026-01-15",
        description: "Coffee shop",
        amount: "-4.50",
        category: "Food & Dining",
        category_source: "bank",
        source_id: null,
        account_id: 11,
        leg: null,
        // §12.7zzz16: the bucket select pre-fills the row's derived bucket
        // — untouched, it carries the same value.
        bucket: "payment",
      },
    ]);
  });
});

describe("ImportsInbox — bank statement processing (§12.7zp)", () => {
  it("posts the statement fields + rows to /api/documents/process", async () => {
    const bankPreview: DocumentPreview = {
      kind: "bank_statement",
      filename: "statement.pdf",
      source: "pdf-text-layer",
      page_count: 1,
      duplicate: false,
      duplicate_of: null,
      warnings: [],
      fields: {
        account: "Navy Federal Checking",
        rows: [
          { date: "2026-01-05", description: "COFFEE SHOP", amount: "-4.50" },
        ],
        rows_status: [{ duplicate: false, errors: [] }],
      },
      ocr_confidence: null,
    };
    const bankProcessed: ImportProcessResult = {
      rows: [
        {
          line: 2,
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
        },
      ],
      importable: 1,
      duplicates: 0,
      transfers_created: 0,
      warnings: [],
    };
    stubApi({
      previews: { "statement.pdf": bankPreview },
    });
    vi.mocked(api.post).mockImplementation((path: string): Promise<unknown> => {
      if (path === "/api/documents/preview") {
        return Promise.resolve(bankPreview);
      }
      if (path === "/api/documents/process") {
        return Promise.resolve(bankProcessed);
      }
      return Promise.resolve({});
    });
    render(<ImportsInbox />);
    selectFiles([fakeFile("statements/statement.pdf", "pdf body", { type: "application/pdf" })]);
    await waitFor(() => {
      expect(screen.getByText("statements/statement.pdf")).toBeInTheDocument();
    });
    // The bank item auto-previews; wait for the Send to Processing button.
    await waitFor(() => {
      expect(
        within(itemCard("statements/statement.pdf")).getByRole("button", {
          name: "Send to Processing",
        }),
      ).toBeInTheDocument();
    });
    fireEvent.click(
      within(itemCard("statements/statement.pdf")).getByRole("button", {
        name: "Send to Processing",
      }),
    );
    await waitFor(() => {
      expect(
        vi
          .mocked(api.post)
          .mock.calls.some(([path]) => path === "/api/documents/process"),
      ).toBe(true);
    });
    await waitFor(() => {
      expect(
        within(itemCard("statements/statement.pdf")).getByText("1 importable"),
      ).toBeInTheDocument();
    });
    const processBody = vi
      .mocked(api.post)
      .mock.calls.find(([path]) => path === "/api/documents/process")?.[1] as {
        kind?: string;
        fields?: Record<string, unknown>;
      };
    expect(processBody["kind"]).toBe("bank_statement");
    expect(processBody["fields"]).toBeTruthy();
  });

  it("routes the processed panel's Accept through the accept endpoint + re-process (§12.7zv)", async () => {
    // The process response carries an Enrich proposal; the item's panel
    // renders it and the hub's accept POST + re-process fire on Accept.
    const bankPreview: DocumentPreview = {
      kind: "bank_statement",
      filename: "statement.pdf",
      source: "pdf-text-layer",
      page_count: 1,
      duplicate: false,
      duplicate_of: null,
      warnings: [],
      fields: {
        account: "Navy Federal Checking",
        rows: [
          { date: "2026-01-05", description: "COFFEE SHOP", amount: "-4.50" },
        ],
        rows_status: [{ duplicate: false, errors: [] }],
      },
      ocr_confidence: null,
    };
    const bankProcessed: ImportProcessResult = {
      rows: [
        {
          line: 2,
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
        },
      ],
      importable: 1,
      duplicates: 0,
      transfers_created: 0,
      warnings: [],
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
      suggest_error: "",
    };
    stubApi({
      previews: { "statement.pdf": bankPreview },
    });
    vi.mocked(api.post).mockImplementation((path: string): Promise<unknown> => {
      if (path === "/api/documents/preview") {
        return Promise.resolve(bankPreview);
      }
      if (path === "/api/documents/process") {
        return Promise.resolve(bankProcessed);
      }
      if (path === "/api/imports/rules/suggestions/accept") {
        return Promise.resolve({
          category_created: false,
          category: "Food & Dining",
          rule: {
            id: 1,
            pattern: "coffee shop",
            category: "Food & Dining",
            priority: 0,
            created_at: "2026-01-05T00:00:00Z",
            updated_at: "2026-01-05T00:00:00Z",
          },
          rerun_updated: 1,
        });
      }
      return Promise.resolve({});
    });
    render(<ImportsInbox />);
    selectFiles([fakeFile("statements/statement.pdf", "pdf body", { type: "application/pdf" })]);
    await waitFor(() => {
      expect(screen.getByText("statements/statement.pdf")).toBeInTheDocument();
    });
    await waitFor(() => {
      expect(
        within(itemCard("statements/statement.pdf")).getByRole("button", {
          name: "Send to Processing",
        }),
      ).toBeInTheDocument();
    });
    fireEvent.click(
      within(itemCard("statements/statement.pdf")).getByRole("button", {
        name: "Send to Processing",
      }),
    );
    await waitFor(() => {
      expect(
        within(itemCard("statements/statement.pdf")).getByText(
          /"coffee shop" → Food & Dining/,
        ),
      ).toBeInTheDocument();
    });
    fireEvent.click(
      within(itemCard("statements/statement.pdf")).getByRole("button", {
        name: "Accept",
      }),
    );
    // The accept POST fires + the item re-processes (2 process POSTs).
    await waitFor(() => {
      expect(
        vi
          .mocked(api.post)
          .mock.calls.some(
            ([path]) => path === "/api/imports/rules/suggestions/accept",
          ),
      ).toBe(true);
      expect(
        vi
          .mocked(api.post)
          .mock.calls.filter(([path]) => path === "/api/documents/process")
          .length,
      ).toBeGreaterThanOrEqual(2);
    });
    const acceptBody = vi
      .mocked(api.post)
      .mock.calls.find(
        ([path]) => path === "/api/imports/rules/suggestions/accept",
      )?.[1] as Record<string, unknown>;
    expect(acceptBody["patterns"]).toEqual(["coffee shop"]);
    expect(acceptBody["category"]).toBe("Food & Dining");
  });
});

/* ------------------------------- test helpers ------------------------------ */

interface Deferred<T> {
  promise: Promise<T>;
  resolve: (value: T) => void;
  reject: (err: unknown) => void;
}

function deferred<T>(): Deferred<T> {
  let resolve!: (value: T) => void;
  let reject!: (err: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}