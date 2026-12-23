import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ImportHistoryCard } from "@/components/imports/ImportHistoryCard";
import { api } from "@/lib/api";
import type { ImportBatch } from "@/types";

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

/**
 * ``api.get`` stub: per-path resolved payloads, or a rejected promise when
 * the stubbed value is an Error (for the failure-state tests).
 */
function stubBatches(batches: ImportBatch[]) {
  vi.mocked(api.get).mockImplementation(((path: string) =>
    path === "/api/imports/batches" ? Promise.resolve(batches) : Promise.resolve([])) as typeof api.get);
}

beforeEach(() => {
  vi.clearAllMocks();
});

describe("ImportHistoryCard", () => {
  it("lists the batch rows with their revert buttons", async () => {
    stubBatches([batch(), batch({ id: 8, filename: "feb.csv" })]);
    render(<ImportHistoryCard />);

    await waitFor(() => {
      expect(screen.getByText("jan.csv")).toBeInTheDocument();
    });
    expect(screen.getByText("feb.csv")).toBeInTheDocument();
    // Active rows carry the revert action.
    expect(
      screen.getByRole("button", { name: /Revert import jan\.csv/i }),
    ).toBeInTheDocument();
  });

  it("shows the empty state when there is no history", async () => {
    stubBatches([]);
    render(<ImportHistoryCard />);

    await waitFor(() => {
      expect(screen.getByText("No imports yet.")).toBeInTheDocument();
    });
  });

  it("renders the error state with Retry when the load fails", async () => {
    vi.mocked(api.get).mockRejectedValue(new Error("boom"));
    render(<ImportHistoryCard />);

    await waitFor(() => {
      expect(screen.getByRole("button", { name: /Retry/i })).toBeInTheDocument();
    });
  });

  it("reverts a batch and reloads the history", async () => {
    stubBatches([batch()]);
    vi.mocked(api.post).mockResolvedValue({ batch_id: 7, reverted: 2 });
    render(<ImportHistoryCard />);

    await waitFor(() => {
      expect(screen.getByText("jan.csv")).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("button", { name: /Revert import jan\.csv/i }));
    fireEvent.click(screen.getByRole("button", { name: /from "jan\.csv"/i }));

    await waitFor(() => {
      expect(api.post).toHaveBeenCalledWith("/api/imports/batches/7/revert");
    });
    // The history reloads after the revert resolves.
    await waitFor(() => {
      expect(api.get).toHaveBeenCalledWith("/api/imports/batches");
    });
  });

  it("surfaces a failed revert in an inline alert", async () => {
    stubBatches([batch()]);
    vi.mocked(api.post).mockRejectedValue(new Error("revert blew up"));
    render(<ImportHistoryCard />);

    await waitFor(() => {
      expect(screen.getByText("jan.csv")).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("button", { name: /Revert import jan\.csv/i }));
    fireEvent.click(screen.getByRole("button", { name: /from "jan\.csv"/i }));

    await waitFor(() => {
      expect(screen.getByText("revert blew up")).toBeInTheDocument();
    });
  });

  it("shows Clear history only when reverted batches exist (§history purge)", async () => {
    stubBatches([batch(), batch({ id: 9, filename: "old.csv", reverted_at: "2026-02-11T12:00:00Z" })]);
    render(<ImportHistoryCard />);

    await waitFor(() => {
      expect(screen.getByText("jan.csv")).toBeInTheDocument();
    });
    expect(
      screen.getByRole("button", { name: /Clear history of 1 reverted batch/i }),
    ).toBeInTheDocument();
  });

  it("hides Clear history when every batch is active", async () => {
    stubBatches([batch()]);
    render(<ImportHistoryCard />);

    await waitFor(() => {
      expect(screen.getByText("jan.csv")).toBeInTheDocument();
    });
    expect(
      screen.queryByRole("button", { name: /Clear history/i }),
    ).toBeNull();
  });

  it("purges the reverted ghosts and reloads the history", async () => {
    stubBatches([
      batch(),
      batch({ id: 9, filename: "old.csv", reverted_at: "2026-02-11T12:00:00Z" }),
    ]);
    vi.mocked(api.post).mockResolvedValue({ purged: 1 });
    render(<ImportHistoryCard />);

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
    // The history reloads after the purge resolves.
    await waitFor(() => {
      expect(api.get).toHaveBeenCalledWith("/api/imports/batches");
    });
  });

  it("surfaces a failed purge in an inline alert", async () => {
    stubBatches([
      batch(),
      batch({ id: 9, filename: "old.csv", reverted_at: "2026-02-11T12:00:00Z" }),
    ]);
    vi.mocked(api.post).mockRejectedValue(new Error("purge blew up"));
    render(<ImportHistoryCard />);

    await waitFor(() => {
      expect(screen.getByText("jan.csv")).toBeInTheDocument();
    });
    fireEvent.click(
      screen.getByRole("button", { name: /Clear history of 1 reverted batch/i }),
    );
    fireEvent.click(screen.getByRole("button", { name: /Remove 1 reverted batch from history/i }));

    await waitFor(() => {
      expect(screen.getByText("purge blew up")).toBeInTheDocument();
    });
  });
});