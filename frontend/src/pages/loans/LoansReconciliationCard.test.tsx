import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { LoansReconciliationCard } from "@/pages/loans/LoansReconciliationCard";
import { api } from "@/lib/api";
import { toast } from "sonner";

import type { ReconciliationResponse } from "@/types";

vi.mock("@/lib/api", () => ({
  api: {
    get: vi.fn(),
    post: vi.fn(),
    put: vi.fn(),
    delete: vi.fn(),
    download: vi.fn(),
  },
}));

vi.mock("sonner", () => ({
  toast: Object.assign(vi.fn(), {
    success: vi.fn(),
    error: vi.fn(),
  }),
}));

const EMPTY: ReconciliationResponse = {
  deposits: [],
  missing_deposit_count: 0,
  transfers: [],
  loans: [],
  flagged_transfer_count: 0,
  status: "ok",
};

/** Render the card with a stubbed reconciliation fetch (§12.7zxh). */
function renderCard(overrides: Partial<Parameters<typeof LoansReconciliationCard>[0]["reconciliation"]> = {}) {
  const reconciliation = {
    data: EMPTY,
    loading: false,
    error: null,
    reload: vi.fn(),
    ...overrides,
  };
  render(<LoansReconciliationCard reconciliation={reconciliation} />);
  return reconciliation;
}

describe("LoansReconciliationCard — the Auto reconcile button (§12.7zxh)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("pairs leftover legs through the auto endpoint and reloads", async () => {
    vi.mocked(api.post).mockResolvedValue({ paired: 2 });
    const reconciliation = renderCard();
    fireEvent.click(screen.getByRole("button", { name: "Auto reconcile" }));
    await waitFor(() => {
      expect(api.post).toHaveBeenCalledWith(
        "/api/accounts/reconciliation/auto",
      );
    });
    await waitFor(() => {
      expect(reconciliation.reload).toHaveBeenCalledTimes(1);
    });
    // The toast reports the paired count.
    expect(toast.success).toHaveBeenCalledWith(
      "Auto-reconciled 2 transfer pairs",
    );
  });

  it("reports the no-match case without a success toast", async () => {
    vi.mocked(api.post).mockResolvedValue({ paired: 0 });
    const reconciliation = renderCard();
    fireEvent.click(screen.getByRole("button", { name: "Auto reconcile" }));
    await waitFor(() => {
      expect(api.post).toHaveBeenCalledWith(
        "/api/accounts/reconciliation/auto",
      );
      expect(reconciliation.reload).toHaveBeenCalledTimes(1);
    });
    // The zero-paired case is an info toast, not a success.
    expect(toast).toHaveBeenCalledWith(
      "No unpaired legs with matching amounts across accounts.",
    );
    expect(toast.success).not.toHaveBeenCalled();
  });

  it("surfaces the error and keeps the card data on failure", async () => {
    vi.mocked(api.post).mockRejectedValue(new Error("boom"));
    const reconciliation = renderCard();
    fireEvent.click(screen.getByRole("button", { name: "Auto reconcile" }));
    await waitFor(() => {
      expect(toast.error).toHaveBeenCalled();
    });
    // The failed request does not reload the section.
    expect(reconciliation.reload).not.toHaveBeenCalled();
  });

  it("disables the button while the request is in flight", async () => {
    let resolvePost: ((value: { paired: number }) => void) | undefined;
    vi.mocked(api.post).mockReturnValue(
      new Promise<{ paired: number }>((resolve) => {
        resolvePost = resolve;
      }),
    );
    renderCard();
    const button = screen.getByRole("button", { name: "Auto reconcile" });
    fireEvent.click(button);
    // Busy state: the button disables and relabels until the POST settles.
    await waitFor(() => {
      expect(
        screen.getByRole("button", { name: "Reconciling…" }),
      ).toBeDisabled();
    });
    resolvePost?.({ paired: 0 });
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Auto reconcile" })).toBeEnabled();
    });
  });
});