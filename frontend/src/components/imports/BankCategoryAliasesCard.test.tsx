import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { BankCategoryAliasesCard } from "@/components/imports/BankCategoryAliasesCard";
import { api } from "@/lib/api";
import type { ImportAliasesResponse } from "@/types";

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

function aliasesResponse(
  entries: Array<{ key: string; bank_category: string; category: string }>,
): ImportAliasesResponse {
  return {
    aliases: entries.map((entry) => ({ ...entry })),
  };
}

function renderCard(reloadNonce?: number) {
  return render(<BankCategoryAliasesCard reloadNonce={reloadNonce} />);
}

function getCallCount(): number {
  return vi.mocked(api.get).mock.calls.length;
}

describe("BankCategoryAliasesCard", () => {
  it("shows the empty state when no mappings exist", async () => {
    vi.mocked(api.get).mockResolvedValue(aliasesResponse([]));
    renderCard();
    await waitFor(() => {
      expect(
        screen.getByText("No bank-category mappings yet"),
      ).toBeInTheDocument();
    });
  });

  it("lists the mappings with their targets", async () => {
    vi.mocked(api.get).mockResolvedValue(
      aliasesResponse([
        { key: "airfare", bank_category: "Airfare", category: "Transportation" },
        { key: "merchandise", bank_category: "Merchandise", category: "Debt Payments" },
      ]),
    );
    renderCard();
    await waitFor(() => {
      expect(screen.getByText("Airfare")).toBeInTheDocument();
    });
    expect(screen.getByText("Merchandise")).toBeInTheDocument();
    expect(screen.getByText("→ Transportation")).toBeInTheDocument();
    expect(screen.getByText("→ Debt Payments")).toBeInTheDocument();
  });

  it("deletes a mapping and reloads the list", async () => {
    vi.mocked(api.get).mockResolvedValue(
      aliasesResponse([
        { key: "merchandise", bank_category: "Merchandise", category: "Debt Payments" },
      ]),
    );
    vi.mocked(api.delete).mockResolvedValue({ deleted: true });
    renderCard();
    await waitFor(() => {
      expect(screen.getByText("Merchandise")).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    await waitFor(() => {
      expect(api.delete).toHaveBeenCalledWith(
        "/api/imports/aliases/merchandise",
      );
    });
    // The refresh re-runs the loader after the delete resolves; polling
    // tolerates any extra StrictMode-driven loads in between.
    await waitFor(() => {
      expect(getCallCount()).toBeGreaterThanOrEqual(2);
    });
  });

  it("renders the error state when the load fails", async () => {
    vi.mocked(api.get).mockRejectedValue(new Error("nope"));
    renderCard();
    await waitFor(() => {
      expect(screen.getByRole("button", { name: /Retry/i })).toBeInTheDocument();
    });
  });

  it("surfaces a failed delete in an inline alert", async () => {
    vi.mocked(api.get).mockResolvedValue(
      aliasesResponse([
        { key: "merchandise", bank_category: "Merchandise", category: "Debt Payments" },
      ]),
    );
    vi.mocked(api.delete).mockRejectedValue(new Error("boom"));
    renderCard();
    await waitFor(() => {
      expect(screen.getByText("Merchandise")).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    await waitFor(() => {
      expect(
        screen.getByText("Could not delete mapping"),
      ).toBeInTheDocument();
    });
  });

  it("reloads when the reload nonce changes", async () => {
    vi.mocked(api.get).mockResolvedValue(aliasesResponse([]));
    const { rerender } = renderCard(0);
    await waitFor(() => {
      expect(getCallCount()).toBeGreaterThanOrEqual(1);
    });
    const callsBefore = getCallCount();
    rerender(<BankCategoryAliasesCard reloadNonce={1} />);
    await waitFor(() => {
      expect(getCallCount()).toBeGreaterThan(callsBefore);
    });
  });
});