import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AccountEditDialog } from "@/components/banking/AccountEditDialog";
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

// Radix Select calls ``scrollIntoView`` on the hovered item; jsdom does not
// implement it. Stub it once on Element.prototype for the whole file.
Element.prototype.scrollIntoView = function scrollIntoView() {};

const ACCOUNT: Account = {
  id: 5,
  institution: "Capital One",
  kind: "credit_card",
  account_number: "6132",
  label: "Capital One Card 6132",
  display_name: "Capital One",
  is_asset: false,
  interest_rate_percent: null,
  lender: "",
  loan_number: "",
  notes: "",
  transaction_count: 0,
  created_at: "2026-12-22T00:00:00Z",
  updated_at: "2026-12-22T00:00:00Z",
};

describe("AccountEditDialog", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("pre-fills the identity fields and saves via PUT", async () => {
    const onSaved = vi.fn();
    render(
      <AccountEditDialog account={ACCOUNT} onCancel={vi.fn()} onSaved={onSaved} />,
    );

    const displayNameInput = screen.getByLabelText(/Display name/i);
    expect(displayNameInput).toHaveValue("Capital One");
    expect(screen.getByLabelText(/^Institution/i)).toHaveValue("Capital One");
    expect(screen.getByLabelText(/^Label/i)).toHaveValue("Capital One Card 6132");

    fireEvent.change(displayNameInput, { target: { value: "C1 Credit" } });
    fireEvent.click(screen.getByRole("button", { name: /Save changes/i }));

    await waitFor(() => {
      expect(api.put).toHaveBeenCalledWith("/api/accounts/5", {
        institution: "Capital One",
        kind: "credit_card",
        account_number: "6132",
        label: "Capital One Card 6132",
        display_name: "C1 Credit",
        is_asset: false,
        interest_rate_percent: null,
        lender: "",
        loan_number: "",
        notes: "",
      });
    });
    await waitFor(() => expect(onSaved).toHaveBeenCalled());
  });

  it("saves the full identity incl. the kind and asset flag (§12.7v)", async () => {
    const onSaved = vi.fn();
    render(
      <AccountEditDialog account={ACCOUNT} onCancel={vi.fn()} onSaved={onSaved} />,
    );

    // Re-type the account: Checking instead of Credit card, asset side.
    fireEvent.click(screen.getByLabelText(/^Type/i));
    fireEvent.click(await screen.findByRole("option", { name: "Checking" }));
    fireEvent.click(screen.getByRole("switch", { name: /Counts as asset/i }));
    fireEvent.click(screen.getByRole("button", { name: /Save changes/i }));

    await waitFor(() => {
      expect(api.put).toHaveBeenCalledWith(
        "/api/accounts/5",
        expect.objectContaining({ kind: "checking", is_asset: true }),
      );
    });
    await waitFor(() => expect(onSaved).toHaveBeenCalled());
  });

  it("sends an empty display name when the field is cleared", async () => {
    const onSaved = vi.fn();
    render(
      <AccountEditDialog account={ACCOUNT} onCancel={vi.fn()} onSaved={onSaved} />,
    );

    fireEvent.change(screen.getByLabelText(/Display name/i), {
      target: { value: "" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Save changes/i }));

    await waitFor(() => {
      expect(api.put).toHaveBeenCalledWith(
        "/api/accounts/5",
        expect.objectContaining({ display_name: "" }),
      );
    });
    await waitFor(() => expect(onSaved).toHaveBeenCalled());
  });

  it("rejects a blank institution without saving", async () => {
    render(
      <AccountEditDialog account={ACCOUNT} onCancel={vi.fn()} onSaved={vi.fn()} />,
    );

    fireEvent.change(screen.getByLabelText(/^Institution/i), {
      target: { value: "  " },
    });
    fireEvent.click(screen.getByRole("button", { name: /Save changes/i }));

    expect(screen.getByText("Institution is required.")).toBeInTheDocument();
    expect(api.put).not.toHaveBeenCalled();
  });

  it("closes on Escape and on a backdrop click", () => {
    const onCancel = vi.fn();
    render(<AccountEditDialog account={ACCOUNT} onCancel={onCancel} onSaved={vi.fn()} />);

    fireEvent.keyDown(window, { key: "Escape" });
    expect(onCancel).toHaveBeenCalled();

    fireEvent.click(screen.getByRole("presentation"));
    expect(onCancel).toHaveBeenCalledTimes(2);
  });
});