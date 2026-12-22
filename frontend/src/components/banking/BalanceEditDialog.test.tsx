import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { BalanceEditDialog } from "@/components/banking/BalanceEditDialog";
import { api } from "@/lib/api";
import type { Account } from "@/types";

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

const ACCOUNT: Account = {
  id: 5,
  institution: "Bank of America",
  kind: "checking",
  account_number: "334028955110",
  label: "BOA Checking",
  is_asset: true,
  interest_rate_percent: null,
  lender: "",
  loan_number: "",
  notes: "",
  balance: "1234.56",
  balance_as_of: "2026-12-01",
  transaction_count: 2,
  created_at: "2026-01-01T00:00:00",
  updated_at: "2026-01-01T00:00:00",
};

describe("BalanceEditDialog", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("pre-fills the stored balance and saves via PUT", async () => {
    vi.mocked(api.put).mockResolvedValue({ ...ACCOUNT } as never);
    const onSaved = vi.fn();
    render(
      <BalanceEditDialog account={ACCOUNT} onCancel={vi.fn()} onSaved={onSaved} />,
    );

    expect(
      screen.getByRole("dialog", { name: "Record balance for BOA Checking" }),
    ).toBeInTheDocument();
    expect(screen.getByLabelText("Balance")).toHaveValue("1234.56");
    expect(screen.getByLabelText("As of")).toHaveValue("2026-12-01");

    fireEvent.change(screen.getByLabelText("Balance"), {
      target: { value: "2000.00" },
    });
    fireEvent.change(screen.getByLabelText("As of"), {
      target: { value: "2026-12-15" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save balance" }));

    await waitFor(() => {
      expect(api.put).toHaveBeenCalledWith("/api/accounts/5", {
        balance: "2000.00",
        balance_as_of: "2026-12-15",
      });
    });
    expect(onSaved).toHaveBeenCalled();
  });

  it("sends nulls when the balance is cleared", async () => {
    vi.mocked(api.put).mockResolvedValue({ ...ACCOUNT } as never);
    const onSaved = vi.fn();
    render(
      <BalanceEditDialog account={ACCOUNT} onCancel={vi.fn()} onSaved={onSaved} />,
    );

    fireEvent.change(screen.getByLabelText("Balance"), {
      target: { value: "" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save balance" }));

    await waitFor(() => {
      expect(api.put).toHaveBeenCalledWith("/api/accounts/5", {
        balance: null,
        balance_as_of: null,
      });
    });
    expect(onSaved).toHaveBeenCalled();
  });

  it("rejects a float-shaped and a bad-date balance without saving", async () => {
    const onSaved = vi.fn();
    render(
      <BalanceEditDialog account={ACCOUNT} onCancel={vi.fn()} onSaved={onSaved} />,
    );

    fireEvent.change(screen.getByLabelText("Balance"), {
      target: { value: "12.345" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save balance" }));
    expect(await screen.findByText("Could not save")).toBeInTheDocument();
    expect(api.put).not.toHaveBeenCalled();

    fireEvent.change(screen.getByLabelText("Balance"), {
      target: { value: "100.00" },
    });
    fireEvent.change(screen.getByLabelText("As of"), {
      target: { value: "12/15/2026" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save balance" }));
    expect(
      await screen.findByText("As-of date must be YYYY-MM-DD."),
    ).toBeInTheDocument();
    expect(api.put).not.toHaveBeenCalled();
    expect(onSaved).not.toHaveBeenCalled();
  });

  it("closes on Escape and on a backdrop click", () => {
    const onCancel = vi.fn();
    render(
      <BalanceEditDialog account={ACCOUNT} onCancel={onCancel} onSaved={vi.fn()} />,
    );

    fireEvent.keyDown(window, { key: "Escape" });
    expect(onCancel).toHaveBeenCalled();

    const backdrop = screen.getByRole("presentation");
    fireEvent.mouseDown(backdrop);
    expect(onCancel).toHaveBeenCalledTimes(2);
  });
});