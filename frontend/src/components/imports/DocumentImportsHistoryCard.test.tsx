import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { DocumentImportsHistoryCard } from "@/components/imports/DocumentImportsHistoryCard";
import { api } from "@/lib/api";
import type { DocumentImport } from "@/types";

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

function auditRow(overrides: Partial<DocumentImport> = {}): DocumentImport {
  return {
    id: 1,
    filename: "eStmt_2026-01-06.pdf",
    source_sha256: "abc123",
    kind: "bank_statement",
    status: "committed",
    warnings: [],
    created_at: "2026-01-06T09:00:00Z",
    ...overrides,
  };
}

function getCallCount(): number {
  return vi.mocked(api.get).mock.calls.length;
}

function renderCard() {
  return render(<DocumentImportsHistoryCard />);
}

beforeEach(() => {
  vi.clearAllMocks();
});

describe("DocumentImportsHistoryCard", () => {
  it("lists every audit row with its kind badge, status and warnings", async () => {
    vi.mocked(api.get).mockResolvedValue([
      auditRow(),
      auditRow({
        id: 2,
        filename: "w2.pdf",
        kind: "w2",
        warnings: ["Low confidence OCR page."],
      }),
      auditRow({ id: 3, filename: "unknown-kind.pdf", kind: "custom_kind" }),
    ]);
    renderCard();
    await waitFor(() => {
      expect(screen.getByText("eStmt_2026-01-06.pdf")).toBeInTheDocument();
    });
    expect(screen.getByText("w2.pdf")).toBeInTheDocument();
    expect(screen.getByText("Bank statement")).toBeInTheDocument();
    expect(screen.getByText("W-2")).toBeInTheDocument();
    // Unknown kinds render their raw string instead of crashing.
    expect(screen.getByText("custom_kind")).toBeInTheDocument();
    expect(screen.getByText("1 warning")).toBeInTheDocument();
    // The badge counts the warnings; the full stored text is listed under
    // the row so the notes are readable, not just counted.
    expect(
      screen.getByText("Low confidence OCR page."),
    ).toBeInTheDocument();
    // The status text shares its node with the timestamp ("… · committed").
    expect(
      screen.getAllByText((content) => content.includes("· committed")).length,
    ).toBe(3);
  });

  it("shows the empty state when nothing was imported", async () => {
    vi.mocked(api.get).mockResolvedValue([]);
    renderCard();
    await waitFor(() => {
      expect(
        screen.getByText("No document imports yet"),
      ).toBeInTheDocument();
    });
  });

  it("renders the error state with Retry when the load fails", async () => {
    vi.mocked(api.get).mockRejectedValue(new Error("nope"));
    renderCard();
    await waitFor(() => {
      expect(screen.getByRole("button", { name: /Retry/i })).toBeInTheDocument();
    });
  });

  it("deletes an audit row and reloads the list", async () => {
    vi.mocked(api.get).mockResolvedValue([auditRow()]);
    vi.mocked(api.delete).mockResolvedValue({ deleted: true });
    renderCard();
    await waitFor(() => {
      expect(screen.getByText("eStmt_2026-01-06.pdf")).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    await waitFor(() => {
      expect(api.delete).toHaveBeenCalledWith("/api/documents/1");
    });
    // The refresh re-runs the loader after the delete resolves; polling
    // tolerates StrictMode-inflated call counts.
    await waitFor(() => {
      expect(getCallCount()).toBeGreaterThanOrEqual(2);
    });
  });

  it("surfaces a failed delete in an inline alert", async () => {
    vi.mocked(api.get).mockResolvedValue([auditRow()]);
    vi.mocked(api.delete).mockRejectedValue(new Error("boom"));
    renderCard();
    await waitFor(() => {
      expect(screen.getByText("eStmt_2026-01-06.pdf")).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    await waitFor(() => {
      expect(
        screen.getByText("Could not delete import"),
      ).toBeInTheDocument();
    });
  });
});