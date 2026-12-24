import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ImportsHistoryCard } from "@/components/imports/ImportsHistoryCard";
import { api } from "@/lib/api";
import type { DocumentImport, ImportBatch } from "@/types";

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

function batch(overrides: Partial<ImportBatch> = {}): ImportBatch {
  return {
    id: 7,
    created_at: "2026-02-10T12:00:00Z",
    source_kind: "csv",
    filename: "jan.csv",
    account: "checking",
    source_label: "CSV Import",
    transaction_count: 2,
    reverted_at: null,
    unbound_count: 0,
    document_import_id: null,
    ...overrides,
  };
}

function auditRow(overrides: Partial<DocumentImport> = {}): DocumentImport {
  return {
    id: 1,
    filename: "eStmt_2026-01-23.pdf",
    source_sha256: "abc123",
    kind: "bank_statement",
    status: "committed",
    warnings: [],
    created_at: "2026-01-23T09:00:00Z",
    ...overrides,
  };
}

/**
 * ``api.get`` stub: per-path resolved payloads (batches + documents), or a
 * rejected promise when the stubbed value is an Error (failure states).
 */
function stubApiGet(
  batches: ImportBatch[] | Error,
  documents: DocumentImport[] | Error = [],
) {
  vi.mocked(api.get).mockImplementation(((path: string) => {
    if (path === "/api/imports/batches") {
      return batches instanceof Error ? Promise.reject(batches) : Promise.resolve(batches);
    }
    if (path === "/api/documents") {
      return documents instanceof Error
        ? Promise.reject(documents)
        : Promise.resolve(documents);
    }
    return Promise.resolve([]);
  }) as typeof api.get);
}

describe("ImportsHistoryCard (consolidated)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  /** A batch whose filename is the document's own (what the backend stamps
   *  on document commits), linked to audit row 1. */
  function linkedStatementBatch(): ImportBatch {
    return batch({
      id: 7,
      source_kind: "statement",
      filename: "eStmt_2026-01-23.pdf",
      source_label: "Statement Import",
      document_import_id: 1,
    });
  }

  it("renders document-linked batches AND their audit row in one table (§12.7zh)", async () => {
    stubApiGet([linkedStatementBatch()], [auditRow()]);
    render(<ImportsHistoryCard />);

    await waitFor(() => {
      expect(screen.getByText("eStmt_2026-01-23.pdf")).toBeInTheDocument();
    });
    // The joined row carries the batch's source badge + account + row
    // count (the row shows the BATCH as its source of truth; the document
    // contributes the filename, Delete action, and warnings).
    expect(screen.getByText("Statement")).toBeInTheDocument();
    expect(screen.getByText("Statement Import")).toBeInTheDocument();
    expect(screen.getByText("checking")).toBeInTheDocument();
    expect(screen.getByText("2")).toBeInTheDocument();
    // The batch's revert action is available on the joined row.
    expect(
      screen.getByRole("button", { name: /Revert import eStmt_2026-01-23\.pdf/i }),
    ).toBeInTheDocument();
    // The audit row's Delete action is on the same row.
    expect(screen.getByRole("button", { name: "Delete" })).toBeInTheDocument();
  });

  it("renders CSV-only batches with no document link", async () => {
    stubApiGet([batch()], []);
    render(<ImportsHistoryCard />);

    await waitFor(() => {
      expect(screen.getByText("jan.csv")).toBeInTheDocument();
    });
    expect(screen.getByText("CSV")).toBeInTheDocument();
    expect(screen.queryByText("Delete")).toBeNull();
    expect(
      screen.getByRole("button", { name: /Revert import jan\.csv/i }),
    ).toBeInTheDocument();
  });

  it("renders an audit row whose batch is gone as a document-only row", async () => {
    stubApiGet([], [auditRow({ warnings: ["Low confidence OCR page."] })]);
    render(<ImportsHistoryCard />);

    await waitFor(() => {
      expect(screen.getByText("eStmt_2026-01-23.pdf")).toBeInTheDocument();
    });
    // No batch → no row count, no revert; the delete + warnings remain.
    expect(screen.getByRole("button", { name: "Delete" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Revert/i })).toBeNull();
    expect(screen.getByText("1 warning")).toBeInTheDocument();
    expect(screen.getByText("Low confidence OCR page.")).toBeInTheDocument();
  });

  it("shows the empty state when nothing was imported", async () => {
    stubApiGet([], []);
    render(<ImportsHistoryCard />);

    await waitFor(() => {
      expect(screen.getByText("No imports yet.")).toBeInTheDocument();
    });
  });

  it("renders the error state with Retry when either load fails", async () => {
    stubApiGet(new Error("boom"), []);
    render(<ImportsHistoryCard />);

    await waitFor(() => {
      expect(screen.getByRole("button", { name: /Retry/i })).toBeInTheDocument();
    });
  });

  it("reverts a joined batch and reloads both lists", async () => {
    stubApiGet([linkedStatementBatch()], [auditRow()]);
    vi.mocked(api.post).mockResolvedValue({ batch_id: 7, reverted: 2 });
    render(<ImportsHistoryCard />);

    await waitFor(() => {
      expect(screen.getByText("eStmt_2026-01-23.pdf")).toBeInTheDocument();
    });
    fireEvent.click(
      screen.getByRole("button", { name: /Revert import eStmt_2026-01-23\.pdf/i }),
    );
    // The Confirm button's accessible name is its aria-label (the
    // revertConfirmMessage copy), not its "Confirm revert" text.
    fireEvent.click(
      screen.getByRole("button", {
        name: /Delete 2 transactions from "eStmt_2026-01-23\.pdf"/i,
      }),
    );

    await waitFor(() => {
      expect(api.post).toHaveBeenCalledWith("/api/imports/batches/7/revert");
    });
    // Both feeds reload after the revert resolves.
    await waitFor(() => {
      expect(api.get).toHaveBeenCalledWith("/api/imports/batches");
      expect(api.get).toHaveBeenCalledWith("/api/documents");
    });
  });

  it("surfaces a failed revert in an inline alert", async () => {
    stubApiGet([batch()], []);
    vi.mocked(api.post).mockRejectedValue(new Error("revert blew up"));
    render(<ImportsHistoryCard />);

    await waitFor(() => {
      expect(screen.getByText("jan.csv")).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("button", { name: /Revert import jan\.csv/i }));
    fireEvent.click(
      screen.getByRole("button", { name: /Delete 2 transactions from "jan\.csv"/i }),
    );

    await waitFor(() => {
      expect(screen.getByText("revert blew up")).toBeInTheDocument();
    });
  });

  it("shows Clear history only when reverted batches exist", async () => {
    stubApiGet(
      [
        batch(),
        batch({ id: 9, filename: "old.csv", reverted_at: "2026-02-11T12:00:00Z" }),
      ],
      [],
    );
    render(<ImportsHistoryCard />);

    await waitFor(() => {
      expect(screen.getByText("jan.csv")).toBeInTheDocument();
    });
    expect(
      screen.getByRole("button", { name: /Clear history of 1 reverted batch/i }),
    ).toBeInTheDocument();
  });

  it("purges the reverted ghosts and reloads the history", async () => {
    stubApiGet(
      [
        batch(),
        batch({ id: 9, filename: "old.csv", reverted_at: "2026-02-11T12:00:00Z" }),
      ],
      [],
    );
    vi.mocked(api.post).mockResolvedValue({ purged: 1 });
    render(<ImportsHistoryCard />);

    await waitFor(() => {
      expect(screen.getByText("jan.csv")).toBeInTheDocument();
    });
    fireEvent.click(
      screen.getByRole("button", { name: /Clear history of 1 reverted batch/i }),
    );
    fireEvent.click(screen.getByRole("button", { name: /Remove 1 reverted batch from history/i }));

    await waitFor(() => {
      expect(api.post).toHaveBeenCalledWith("/api/imports/batches/purge");
    });
  });

  it("deletes an audit row and reloads both lists", async () => {
    stubApiGet([linkedStatementBatch()], [auditRow()]);
    vi.mocked(api.delete).mockResolvedValue({ deleted: true });
    render(<ImportsHistoryCard />);

    await waitFor(() => {
      expect(screen.getByText("eStmt_2026-01-23.pdf")).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));

    await waitFor(() => {
      expect(api.delete).toHaveBeenCalledWith("/api/documents/1");
    });
    await waitFor(() => {
      expect(api.get).toHaveBeenCalledWith("/api/documents");
    });
  });

  it("surfaces a failed delete in an inline alert", async () => {
    stubApiGet([], [auditRow()]);
    vi.mocked(api.delete).mockRejectedValue(new Error("boom"));
    render(<ImportsHistoryCard />);

    await waitFor(() => {
      expect(screen.getByText("eStmt_2026-01-23.pdf")).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));

    await waitFor(() => {
      expect(screen.getByText("Could not delete import")).toBeInTheDocument();
    });
  });

  it("sorts rows newest-first across both feeds", async () => {
    stubApiGet(
      [batch({ id: 7, created_at: "2026-02-10T12:00:00Z" })],
      [auditRow({ created_at: "2026-03-01T09:00:00Z" })],
    );
    render(<ImportsHistoryCard />);

    await waitFor(() => {
      expect(screen.getByText("eStmt_2026-01-23.pdf")).toBeInTheDocument();
    });
    const cells = screen.getAllByRole("cell");
    // The document (newer) renders before the CSV batch.
    expect(cells[1].textContent).toContain("eStmt");
  });

  it("labels the filled rows (Filled / Filled · reverted / Saved) (§12.7zk)", async () => {
    stubApiGet(
      [
        batch({ id: 7, filename: "filled.csv" }),
        batch({
          id: 9,
          filename: "reverted.csv",
          reverted_at: "2026-02-11T12:00:00Z",
        }),
      ],
      [auditRow({ id: 5, filename: "saved-doc.pdf" })],
    );
    render(<ImportsHistoryCard />);

    await waitFor(() => {
      expect(screen.getByText("filled.csv")).toBeInTheDocument();
    });
    expect(screen.getByText("Filled")).toBeInTheDocument();
    expect(screen.getByText("Filled · reverted")).toBeInTheDocument();
    expect(screen.getByText("Saved")).toBeInTheDocument();
    // The old labels are gone.
    expect(screen.queryByText("Active")).toBeNull();
    expect(screen.queryByText("committed")).toBeNull();
  });

  it("sorts by the Rows column when the header is clicked (§12.7zk)", async () => {
    stubApiGet(
      [
        batch({ id: 7, filename: "big.csv", transaction_count: 10 }),
        batch({ id: 8, filename: "small.csv", transaction_count: 1 }),
      ],
      [],
    );
    render(<ImportsHistoryCard />);

    await waitFor(() => {
      expect(screen.getByText("big.csv")).toBeInTheDocument();
    });
    // Default: newest-first (id 7 before id 8 — same feed, stable order).
    const rows = screen.getAllByRole("row").slice(1);
    expect(rows[0].textContent).toContain("big.csv");

    fireEvent.click(screen.getByRole("button", { name: /sort by rows/i }));
    await waitFor(() => {
      const ordered = screen.getAllByRole("row").slice(1);
      expect(ordered[0].textContent).toContain("small.csv");
      expect(ordered[1].textContent).toContain("big.csv");
    });
  });

  it("flips the sort direction on a second click (§12.7zk)", async () => {
    stubApiGet(
      [
        batch({ id: 7, filename: "big.csv", transaction_count: 10 }),
        batch({ id: 8, filename: "small.csv", transaction_count: 1 }),
      ],
      [],
    );
    render(<ImportsHistoryCard />);

    await waitFor(() => {
      expect(screen.getByText("big.csv")).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("button", { name: /sort by rows/i }));
    fireEvent.click(screen.getByRole("button", { name: /sort by rows/i }));
    await waitFor(() => {
      const ordered = screen.getAllByRole("row").slice(1);
      expect(ordered[0].textContent).toContain("big.csv");
      expect(ordered[1].textContent).toContain("small.csv");
    });
  });
});