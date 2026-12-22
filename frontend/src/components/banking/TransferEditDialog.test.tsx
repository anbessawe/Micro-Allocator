import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { TransferEditDialog } from "@/components/banking/TransferEditDialog";
import { api } from "@/lib/api";
import type { Account, Transaction, TransferRow } from "@/types";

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

// Radix Select calls ``scrollIntoView`` on the hovered item; jsdom does not
// implement it. Stub it once on Element.prototype for the whole file.
Element.prototype.scrollIntoView = function scrollIntoView() {};

const ACCOUNTS: Account[] = [
  {
    id: 1,
    institution: "Bank of America",
    kind: "checking",
    account_number: "334028955110",
    label: "BOA Checking",
    is_asset: true,
    interest_rate_percent: null,
    lender: "",
    loan_number: "",
    notes: "",
    transaction_count: 2,
    created_at: "2026-01-01T00:00:00",
    updated_at: "2026-01-01T00:00:00",
  },
  {
    id: 2,
    institution: "Navy Federal",
    kind: "savings",
    account_number: "3097190072",
    label: "NFCU Savings",
    is_asset: true,
    interest_rate_percent: null,
    lender: "",
    loan_number: "",
    notes: "",
    transaction_count: 0,
    created_at: "2026-01-01T00:00:00",
    updated_at: "2026-01-01T00:00:00",
  },
];

const LEGS: Transaction[] = [
  {
    id: 101,
    date: "2026-12-15T00:00:00",
    description: "Transfer To Checking",
    amount: "-300.00",
    category: "Transfers",
    subcategory: "",
    is_child_support: false,
    source: "Statement Import",
    notes: "",
  },
  {
    id: 102,
    date: "2026-12-15T00:00:00",
    description: "Transfer From Shares",
    amount: "300.00",
    category: "Transfers",
    subcategory: "",
    is_child_support: false,
    source: "Statement Import",
    notes: "",
  },
];

const ROW: TransferRow = {
  id: 8,
  transfer_date: "2026-12-15T00:00:00",
  amount: "300.00",
  from_account_id: 1,
  to_account_id: null,
  from_label: "BOA Checking",
  to_label: "",
  note: "Single leg",
  partially_bound: true,
};

function stubGet(overrides: Record<string, unknown> = {}) {
  const responses: Record<string, unknown> = {
    "/api/accounts": { accounts: ACCOUNTS },
    "/api/tracker/transactions?category=Transfers": LEGS,
    ...overrides,
  };
  vi.mocked(api.get).mockImplementation(((path: string) =>
    responses[path] instanceof Error
      ? Promise.reject(responses[path])
      : Promise.resolve(responses[path])) as typeof api.get);
}

describe("TransferEditDialog", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    stubGet();
  });

  it("pre-fills from the row and saves via PUT", async () => {
    vi.mocked(api.put).mockResolvedValue({ ...ROW } as never);
    const onSaved = vi.fn();
    render(
      <TransferEditDialog
        row={ROW}
        accounts={ACCOUNTS}
        accountsLoading={false}
        accountsError={null}
        onRetryAccounts={vi.fn()}
        onCancel={vi.fn()}
        onSaved={onSaved}
        onDeleted={vi.fn()}
      />,
    );

    expect(screen.getByRole("dialog", { name: "Edit transfer" })).toBeInTheDocument();
    expect(screen.getByLabelText("Note")).toHaveValue("Single leg");
    expect(screen.getByLabelText("Amount")).toHaveValue("300.00");

    fireEvent.change(screen.getByLabelText("Note"), {
      target: { value: "Fixed leg pairing" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() => {
      expect(api.put).toHaveBeenCalledWith(
        "/api/accounts/transfers/8",
        expect.objectContaining({ note: "Fixed leg pairing" }),
      );
    });
    expect(onSaved).toHaveBeenCalled();
  });

  it("re-links the legs and disables the amount field", async () => {
    vi.mocked(api.put).mockResolvedValue({ ...ROW } as never);
    render(
      <TransferEditDialog
        row={ROW}
        accounts={ACCOUNTS}
        accountsLoading={false}
        accountsError={null}
        onRetryAccounts={vi.fn()}
        onCancel={vi.fn()}
        onSaved={vi.fn()}
        onDeleted={vi.fn()}
      />,
    );

    // Wait for the legs fetch to resolve: the leg selects render their
    // "Leave unpaired" option only once the fetch settles. Each select
    // carries the option in a hidden native <option> and a rendered item,
    // so the count is 2 selects × 2 renderings = 4.
    await waitFor(() => {
      expect(screen.getAllByText("Leave unpaired").length).toBeGreaterThanOrEqual(2);
    });
    const outflow = document.querySelectorAll("[aria-label='Leg transaction']")[0] as HTMLElement;
    expect(outflow).not.toBeUndefined();
    fireEvent.click(outflow);
    await waitFor(() => {
      expect(screen.getAllByText(/Transfer To Checking/).length).toBeGreaterThan(0);
    });
    fireEvent.click(screen.getAllByText(/Transfer To Checking/).at(-1) as HTMLElement);

    // The amount field is now disabled (backend re-derives it).
    await waitFor(() => {
      expect(screen.getByLabelText("Amount")).toBeDisabled();
    });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => {
      expect(api.put).toHaveBeenCalledWith(
        "/api/accounts/transfers/8",
        expect.objectContaining({ outflow_leg_id: 101 }),
      );
    });
  });

  it("surfaces the backend 400 detail inside the dialog", async () => {
    vi.mocked(api.put).mockRejectedValue(
      new Error("Transfer amount 999.99 does not match the outflow leg's 300.00"),
    );
    render(
      <TransferEditDialog
        row={ROW}
        accounts={ACCOUNTS}
        accountsLoading={false}
        accountsError="Accounts blew up"
        onRetryAccounts={vi.fn()}
        onCancel={vi.fn()}
        onSaved={vi.fn()}
        onDeleted={vi.fn()}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => {
      expect(screen.getByText("Could not save")).toBeInTheDocument();
      expect(
        screen.getByText(/does not match the outflow leg/),
      ).toBeInTheDocument();
    });
  });

  it("deletes the transfer on demand", async () => {
    vi.mocked(api.delete).mockResolvedValue(undefined as never);
    const onDeleted = vi.fn();
    render(
      <TransferEditDialog
        row={ROW}
        accounts={ACCOUNTS}
        accountsLoading={false}
        accountsError={null}
        onRetryAccounts={vi.fn()}
        onCancel={vi.fn()}
        onSaved={vi.fn()}
        onDeleted={onDeleted}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: /Delete transfer/ }));
    await waitFor(() => {
      expect(api.delete).toHaveBeenCalledWith("/api/accounts/transfers/8");
      expect(onDeleted).toHaveBeenCalled();
    });
  });

  it("closes on Escape without saving", () => {
    const onCancel = vi.fn();
    render(
      <TransferEditDialog
        row={ROW}
        accounts={ACCOUNTS}
        accountsLoading={false}
        accountsError={null}
        onRetryAccounts={vi.fn()}
        onCancel={onCancel}
        onSaved={vi.fn()}
        onDeleted={vi.fn()}
      />,
    );

    fireEvent.keyDown(window, { key: "Escape" });
    expect(onCancel).toHaveBeenCalledTimes(1);
    expect(api.put).not.toHaveBeenCalled();
  });

  it("shows loading/error states for the accounts and legs", async () => {
    stubGet({
      "/api/accounts": new Error("Accounts blew up"),
      "/api/tracker/transactions?category=Transfers": new Error("Legs blew up"),
    });
    render(
      <TransferEditDialog
        row={ROW}
        accounts={[]}
        accountsLoading={false}
        accountsError="Accounts blew up"
        onRetryAccounts={vi.fn()}
        onCancel={vi.fn()}
        onSaved={vi.fn()}
        onDeleted={vi.fn()}
      />,
    );

    // Both selects show their failure + retry affordance.
    expect(screen.getAllByText("Accounts failed to load.").length).toBe(2);
    await waitFor(() => {
      expect(screen.getAllByText("Legs failed to load.").length).toBe(2);
    });
  });
});