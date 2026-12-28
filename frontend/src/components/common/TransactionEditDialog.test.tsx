import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  TransactionEditDialog,
  type EditableTransactionRow,
} from "@/components/common/TransactionEditDialog";
import { api } from "@/lib/api";
import type {
  AccountsResponse,
  Category,
  FinancialInstitutionsResponse,
  ImportBatch,
  IncomeSourcesResponse,
  TransfersResponse,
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
    name: "Salary",
    description: "Paychecks",
    is_income: true,
    parent_category: null,
    usage_count: 2,
  },
  {
    id: 2,
    name: "Other Expenses",
    description: "Misc outflows",
    is_income: false,
    parent_category: null,
    usage_count: 5,
  },
  {
    id: 3,
    name: "Transfers",
    description: "Inter-account moves",
    is_income: false,
    is_transfer: true,
    parent_category: null,
    usage_count: 3,
  },
];

const SOURCES: IncomeSourcesResponse = {
  sources: [
    {
      id: 11,
      name: "Assurecare",
      kind: "personal",
      notes: "",
      created_at: "2026-01-01T00:00:00",
      updated_at: "2026-01-01T00:00:00",
    },
  ],
};

/** §12.7zm: the account-binding select's fixture list. */
const ACCOUNTS: AccountsResponse = {
  accounts: [
    {
      id: 7,
      institution: "Bank of America",
      kind: "checking",
      account_number: "334028955110",
      label: "BOA Checking",
      display_name: "My Checking",
      is_asset: true,
      interest_rate_percent: null,
      lender: "",
      loan_number: "",
      notes: "",
      balance: "1000.00",
      balance_as_of: "2026-12-01",
      transaction_count: 3,
      created_at: "2026-01-01T00:00:00",
      updated_at: "2026-01-01T00:00:00",
    },
    {
      id: 8,
      institution: "Capital One",
      kind: "credit_card",
      account_number: "4400660027202802",
      label: "CapOne Card",
      display_name: "",
      is_asset: false,
      interest_rate_percent: null,
      lender: "",
      loan_number: "",
      notes: "",
      balance: "-900.00",
      balance_as_of: "2026-12-01",
      transaction_count: 1,
      created_at: "2026-01-01T00:00:00",
      updated_at: "2026-01-01T00:00:00",
    },
  ],
};

/** §12.7zxy: the Row-details fixtures — the institution tier, the import
 *  batch and the transfers ledger the Bound column resolves through. */
const INSTITUTIONS: FinancialInstitutionsResponse = {
  institutions: [
    { id: 21, canonical_name: "Bank of America", aliases: ["BOA"], created_at: "2026-01-01T00:00:00" },
    { id: 22, canonical_name: "Capital One", aliases: [], created_at: "2026-01-01T00:00:00" },
  ],
};

const BATCHES: ImportBatch[] = [
  {
    id: 31,
    created_at: "2026-12-15T10:00:00",
    source_kind: "csv",
    filename: "december.csv",
    account: "checking",
    source_label: "CSV Import",
    transaction_count: 2,
    reverted_at: null,
    unbound_count: 0,
    document_import_id: null,
  },
];

const TRANSFERS: TransfersResponse = {
  transfers: [
    {
      id: 41,
      transfer_date: "2026-12-15T00:00:00",
      amount: "300.00",
      from_account_id: 7,
      to_account_id: 8,
      from_label: "My Checking",
      to_label: "CapOne Card",
      note: "Card payment",
      partially_bound: false,
    },
  ],
  total_transfers: "300.00",
  transfer_count: 1,
};

/** The full-row fixture — the dialog's row type is the whole
 *  ``Transaction`` (§12.7zxy), so the test carries every derived column's
 *  inputs: the account binding, the institution stamp, the batch, the
 *  audit timestamps. */
const ROW: EditableTransactionRow = {
  id: 42,
  date: "2026-12-15T12:00:00",
  description: "MISC CHARGE",
  amount: "-50.00",
  category: "Other Expenses",
  subcategory: "",
  is_child_support: false,
  source: "Manual",
  notes: "",
  source_id: null,
  account_id: 7,
  financial_institution_id: 21,
  import_batch_id: 31,
  transfer_pair_id: null,
  direction: null,
  bucket: null,
  created_at: "2026-12-15T12:00:00",
  updated_at: null,
};

/** §12.7zxy: the PAIRED-row fixture — the Bound column resolves the
 *  transfer's counterpart side (outflow → the TO side, account 8). */
const PAIRED_ROW: EditableTransactionRow = {
  ...ROW,
  id: 43,
  amount: "-300.00",
  category: "Transfers",
  account_id: 7,
  transfer_pair_id: 41,
  direction: "outflow",
};

function stubGet(overrides: Record<string, unknown> = {}) {
  const responses: Record<string, unknown> = {
    "/api/tracker/categories": CATEGORIES,
    "/api/incomes/sources": SOURCES,
    "/api/accounts": ACCOUNTS,
    "/api/accounts/institutions": INSTITUTIONS,
    "/api/imports/batches": BATCHES,
    "/api/accounts/transfers": TRANSFERS,
    ...overrides,
  };
  vi.mocked(api.get).mockImplementation(((path: string) =>
    responses[path] instanceof Error
      ? Promise.reject(responses[path])
      : Promise.resolve(responses[path])) as typeof api.get);
}

/**
 * Find the dialog's "Income source" SelectTrigger by its aria-label — the
 * Radix Select trigger is a `<button role="combobox">`, but matching by
 * the aria-label attribute avoids relying on the computed accessible name
 * (the dialog's own title participates in it). Returns `null` while the
 * sources fetch is still loading (the placeholder renders instead), so
 * callers must re-query inside `waitFor` — a captured reference goes stale
 * on slow CI runners.
 */
function sourceSelectTrigger(): HTMLElement | null {
  return document.querySelector("[aria-label='Income source']") as
    | HTMLElement
    | null;
}

/** §12.7zm: the dialog's "Account" SelectTrigger, same aria-label lookup. */
function accountSelectTrigger(): HTMLElement | null {
  return document.querySelector("[aria-label='Account']") as HTMLElement | null;
}

describe("TransactionEditDialog", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    stubGet();
  });

  it("pre-fills the form from the row and saves via PUT", async () => {
    vi.mocked(api.put).mockResolvedValue({ ...ROW } as never);
    const onSaved = vi.fn();
    render(
      <TransactionEditDialog
        row={ROW}
        categories={CATEGORIES}
        categoriesLoading={false}
        categoriesError={null}
        onRetryCategories={vi.fn()}
        onCancel={vi.fn()}
        onSaved={onSaved}
      />,
    );

    // The dialog is open and pre-filled.
    expect(screen.getByRole("dialog", { name: "Edit transaction" })).toBeInTheDocument();
    const amountInput = screen.getByLabelText("Amount (signed)");
    expect(amountInput).toHaveValue("-50.00");
    const descriptionInput = screen.getByLabelText("Description");
    expect(descriptionInput).toHaveValue("MISC CHARGE");
    const notes = screen.getByLabelText("Notes");
    expect(notes).toHaveValue("");

    // Change the amount + description and submit.
    fireEvent.change(amountInput, { target: { value: "-75.25" } });
    fireEvent.change(descriptionInput, { target: { value: "CORRECTED CHARGE" } });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() => {
      expect(api.put).toHaveBeenCalledWith("/api/tracker/transactions/42", {
        date: expect.any(String),
        description: "CORRECTED CHARGE",
        amount: "-75.25",
        category: "Other Expenses",
        subcategory: "",
        is_child_support: false,
        source: "Manual",
        notes: "",
        account_id: 7,
        source_id: null,
        // §12.7zxk: the full-row PUT carries the bucket; an untagged row
        // sends null.
        bucket: null,
      });
    });
    expect(onSaved).toHaveBeenCalled();
  });

  it("edits the bucket and PUTs it (§12.7zxk)", async () => {
    // A tagged row: the dialog pre-fills the bucket from it.
    const tagged: EditableTransactionRow = { ...ROW, bucket: "payment" };
    vi.mocked(api.put).mockResolvedValue({ ...tagged, bucket: "loan" } as never);
    render(
      <TransactionEditDialog
        row={tagged}
        categories={CATEGORIES}
        categoriesLoading={false}
        categoriesError={null}
        onRetryCategories={vi.fn()}
        onCancel={vi.fn()}
        onSaved={vi.fn()}
      />,
    );

    // The trigger shows the row's tag; open it and pick Loan.
    await waitFor(() => {
      expect(document.querySelector("[aria-label='Bucket']")).not.toBeNull();
    });
    const trigger = document.querySelector("[aria-label='Bucket']") as HTMLElement;
    expect(trigger).toHaveTextContent("Payment");
    fireEvent.click(trigger);
    await waitFor(() => {
      expect(screen.getAllByText("Loan").length).toBeGreaterThan(0);
    });
    fireEvent.click(screen.getAllByText("Loan").at(-1) as HTMLElement);
    await waitFor(() => {
      expect(trigger).toHaveTextContent("Loan");
    });

    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => {
      expect(api.put).toHaveBeenCalledWith(
        "/api/tracker/transactions/42",
        expect.objectContaining({ bucket: "loan" }),
      );
    });
  });

  it("surfaces the backend 400 detail inside the dialog", async () => {
    vi.mocked(api.put).mockRejectedValue(
      new Error("Payment transactions must have a negative amount"),
    );
    render(
      <TransactionEditDialog
        row={ROW}
        categories={CATEGORIES}
        categoriesLoading={false}
        categoriesError={null}
        onRetryCategories={vi.fn()}
        onCancel={vi.fn()}
        onSaved={vi.fn()}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() => {
      expect(screen.getByText("Could not save")).toBeInTheDocument();
      expect(
        screen.getByText("Payment transactions must have a negative amount"),
      ).toBeInTheDocument();
    });
  });

  it("closes on Escape without saving", async () => {
    const onCancel = vi.fn();
    render(
      <TransactionEditDialog
        row={ROW}
        categories={CATEGORIES}
        categoriesLoading={false}
        categoriesError={null}
        onRetryCategories={vi.fn()}
        onCancel={onCancel}
        onSaved={vi.fn()}
      />,
    );

    fireEvent.keyDown(window, { key: "Escape" });
    expect(onCancel).toHaveBeenCalledTimes(1);
    expect(api.put).not.toHaveBeenCalled();
  });

  it("shows a loading state while categories resolve", () => {
    render(
      <TransactionEditDialog
        row={ROW}
        categories={[]}
        categoriesLoading
        categoriesError={null}
        onRetryCategories={vi.fn()}
        onCancel={vi.fn()}
        onSaved={vi.fn()}
      />,
    );
    expect(screen.getByText("Loading categories…")).toBeInTheDocument();
  });

  it("offers retry when the category fetch fails", () => {
    const onRetry = vi.fn();
    render(
      <TransactionEditDialog
        row={ROW}
        categories={[]}
        categoriesLoading={false}
        categoriesError="Network error"
        onRetryCategories={onRetry}
        onCancel={vi.fn()}
        onSaved={vi.fn()}
      />,
    );
    expect(screen.getByText("Categories failed to load.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(onRetry).toHaveBeenCalledTimes(1);
  });

  it("binds an income source when one is selected", async () => {
    vi.mocked(api.put).mockResolvedValue({ ...ROW, source_id: 11 } as never);
    render(
      <TransactionEditDialog
        row={ROW}
        categories={CATEGORIES}
        categoriesLoading={false}
        categoriesError={null}
        onRetryCategories={vi.fn()}
        onCancel={vi.fn()}
        onSaved={vi.fn()}
      />,
    );

    // The sources field renders a loading placeholder while the fetch
    // resolves, then the closed trigger showing the "Unassigned" binding.
    await waitFor(() => {
      expect(screen.getByText("Loading sources…")).toBeInTheDocument();
    });
    // Re-query inside waitFor: on slow runners the sources fetch resolves
    // after the first capture, replacing the placeholder with the trigger.
    await waitFor(() => {
      const trigger = sourceSelectTrigger();
      expect(trigger).not.toBeNull();
      expect(trigger).toHaveTextContent("Unassigned");
    });
    const sourceSelect = sourceSelectTrigger() as HTMLElement;
    // Open the Select.
    fireEvent.click(sourceSelect);
    await waitFor(() => {
      // The hidden native <option> and the rendered item both carry the name.
      expect(screen.getAllByText("Assurecare").length).toBeGreaterThan(0);
    });
    fireEvent.click(screen.getAllByText("Assurecare").at(-1) as HTMLElement);
    // The trigger now displays the selected source name.
    await waitFor(() => {
      expect(sourceSelect).toHaveTextContent("Assurecare");
    });

    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => {
      expect(api.put).toHaveBeenCalledWith(
        "/api/tracker/transactions/42",
        expect.objectContaining({ source_id: 11 }),
      );
    });
  });

  it("rebinds the account from the account select", async () => {
    vi.mocked(api.put).mockResolvedValue({ ...ROW, account_id: 8 } as never);
    render(
      <TransactionEditDialog
        row={ROW}
        categories={CATEGORIES}
        categoriesLoading={false}
        categoriesError={null}
        onRetryCategories={vi.fn()}
        onCancel={vi.fn()}
        onSaved={vi.fn()}
      />,
    );

    // The account select opens on the row's existing binding ("My
    // Checking" = account 7). Re-query inside waitFor: the accounts fetch
    // resolves after the first render.
    await waitFor(() => {
      const trigger = accountSelectTrigger();
      expect(trigger).not.toBeNull();
      expect(trigger).toHaveTextContent("My Checking");
    });
    const accountSelect = accountSelectTrigger() as HTMLElement;
    fireEvent.click(accountSelect);
    await waitFor(() => {
      expect(screen.getAllByText("CapOne Card").length).toBeGreaterThan(0);
    });
    fireEvent.click(screen.getAllByText("CapOne Card").at(-1) as HTMLElement);
    await waitFor(() => {
      expect(accountSelect).toHaveTextContent("CapOne Card");
    });

    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => {
      expect(api.put).toHaveBeenCalledWith(
        "/api/tracker/transactions/42",
        expect.objectContaining({ account_id: 8 }),
      );
    });
  });

  it("unbinds the account when 'Unbound' is selected", async () => {
    vi.mocked(api.put).mockResolvedValue({ ...ROW, account_id: null } as never);
    render(
      <TransactionEditDialog
        row={ROW}
        categories={CATEGORIES}
        categoriesLoading={false}
        categoriesError={null}
        onRetryCategories={vi.fn()}
        onCancel={vi.fn()}
        onSaved={vi.fn()}
      />,
    );

    await waitFor(() => {
      const trigger = accountSelectTrigger();
      expect(trigger).not.toBeNull();
      expect(trigger).toHaveTextContent("My Checking");
    });
    const accountSelect = accountSelectTrigger() as HTMLElement;
    fireEvent.click(accountSelect);
    await waitFor(() => {
      expect(screen.getAllByText("Unbound").length).toBeGreaterThan(0);
    });
    fireEvent.click(screen.getAllByText("Unbound").at(-1) as HTMLElement);
    await waitFor(() => {
      expect(accountSelect).toHaveTextContent("Unbound");
    });

    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => {
      expect(api.put).toHaveBeenCalledWith(
        "/api/tracker/transactions/42",
        expect.objectContaining({ account_id: null }),
      );
    });
  });

  it("§12.7zxy: renders the Row-details block from the shared derivations", async () => {
    render(
      <TransactionEditDialog
        row={ROW}
        categories={CATEGORIES}
        categoriesLoading={false}
        categoriesError={null}
        onRetryCategories={vi.fn()}
        onCancel={vi.fn()}
        onSaved={vi.fn()}
      />,
    );

    await waitFor(() => {
      expect(screen.getByText("Row details")).toBeInTheDocument();
    });
    const dl = screen.getByText("Row details").parentElement as HTMLElement;
    const value = (label: string): string => {
      const term = Array.from(dl.querySelectorAll("div")).find((entry) =>
        entry.querySelector("dt")?.textContent?.includes(label),
      );
      return term?.querySelector("dd")?.textContent ?? "";
    };

    expect(value("ID")).toBe("42");
    // The account type is the bound account's KIND in human words — the
    // same derivation the grid's column runs.
    expect(value("Account type")).toBe("Checking");
    expect(value("Account #")).toBe("334028955110");
    // The stamped institution FK resolves through the institution list.
    expect(value("Financial institution")).toBe("Bank of America");
    // A non-transfer row: Leg/Bound are em dashes, the transfer type is
    // Payment, the direction the sign split.
    expect(value("Leg")).toBe("—");
    expect(value("Bound")).toBe("—");
    expect(value("Transfer type")).toBe("Payment");
    expect(value("Direction")).toBe("Outflow");
    // The batch id joins the batches list to its filename.
    expect(value("Imported from")).toBe("december.csv");
    expect(value("Audit")).toContain("Imported");
    // §12.7zzy: the "Goes to" detail is the BOUND-ACCOUNT NAME (the same
    // rule as the grid's column) — the row's bound account's display name.
    expect(value("Goes to")).toBe("My Checking");
  });

  it("§12.7zxy: a paired row shows the transfer labels (Paired / counterpart)", async () => {
    render(
      <TransactionEditDialog
        row={PAIRED_ROW}
        categories={CATEGORIES}
        categoriesLoading={false}
        categoriesError={null}
        onRetryCategories={vi.fn()}
        onCancel={vi.fn()}
        onSaved={vi.fn()}
      />,
    );

    await waitFor(() => {
      expect(screen.getByText("Row details")).toBeInTheDocument();
    });
    const dl = screen.getByText("Row details").parentElement as HTMLElement;
    const value = (label: string): string => {
      const term = Array.from(dl.querySelectorAll("div")).find((entry) =>
        entry.querySelector("dt")?.textContent?.includes(label),
      );
      return term?.querySelector("dd")?.textContent ?? "";
    };

    expect(value("Leg")).toBe("Paired");
    // The outflow leg resolves to the transfer's TO side (account 8).
    expect(value("Bound")).toBe("CapOne Card");
    expect(value("Transfer type")).toBe("Transfer");
    // §12.7zzy: the "Goes to" detail is the bound-ACCOUNT NAME, not the
    // tab — the paired row's account (7, "My Checking") is where it lands.
    expect(value("Goes to")).toBe("My Checking");
  });

  it("§12.7zxy: a failed lookup degrades its detail to the fallback value", async () => {
    // The transfers fetch fails — the Bound column degrades to the
    // derivation's own fallback ("Unpaired"), never an error state.
    stubGet({ "/api/accounts/transfers": new Error("Network error") });
    render(
      <TransactionEditDialog
        row={PAIRED_ROW}
        categories={CATEGORIES}
        categoriesLoading={false}
        categoriesError={null}
        onRetryCategories={vi.fn()}
        onCancel={vi.fn()}
        onSaved={vi.fn()}
      />,
    );

    await waitFor(() => {
      expect(screen.getByText("Row details")).toBeInTheDocument();
    });
    const dl = screen.getByText("Row details").parentElement as HTMLElement;
    const value = (label: string): string => {
      const term = Array.from(dl.querySelectorAll("div")).find((entry) =>
        entry.querySelector("dt")?.textContent?.includes(label),
      );
      return term?.querySelector("dd")?.textContent ?? "";
    };
    expect(value("Bound")).toBe("Unpaired");
    // The rest of the block stays alive (the accounts fetch succeeded).
    expect(value("Account type")).toBe("Checking");
  });

  it("§12.7zxy: a still-loading lookup renders an ellipsis", async () => {
    // A never-resolving fetch keeps the loading state: the detail renders
    // "…" instead of a wrong label.
    stubGet({ "/api/imports/batches": new Promise(() => undefined) });
    render(
      <TransactionEditDialog
        row={ROW}
        categories={CATEGORIES}
        categoriesLoading={false}
        categoriesError={null}
        onRetryCategories={vi.fn()}
        onCancel={vi.fn()}
        onSaved={vi.fn()}
      />,
    );

    await waitFor(() => {
      expect(screen.getByText("Row details")).toBeInTheDocument();
    });
    const dl = screen.getByText("Row details").parentElement as HTMLElement;
    const value = (label: string): string => {
      const term = Array.from(dl.querySelectorAll("div")).find((entry) =>
        entry.querySelector("dt")?.textContent?.includes(label),
      );
      return term?.querySelector("dd")?.textContent ?? "";
    };
    expect(value("Imported from")).toBe("…");
    // The leg column ALSO reads the batches fetch — same degradation.
    expect(value("Leg")).toBe("…");
    // A lookup that already resolved renders its value (no ellipsis).
    expect(value("Account type")).toBe("Checking");
  });

  it("keeps the row's binding when the accounts fetch fails", async () => {
    stubGet({ "/api/accounts": new Error("Network error") });
    vi.mocked(api.put).mockResolvedValue({ ...ROW } as never);
    render(
      <TransactionEditDialog
        row={ROW}
        categories={CATEGORIES}
        categoriesLoading={false}
        categoriesError={null}
        onRetryCategories={vi.fn()}
        onCancel={vi.fn()}
        onSaved={vi.fn()}
      />,
    );

    await waitFor(() => {
      expect(screen.getByText("Accounts failed to load.")).toBeInTheDocument();
    });
    // The binding is never lost on a failed fetch — the PUT still carries
    // the row's account id.
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => {
      expect(api.put).toHaveBeenCalledWith(
        "/api/tracker/transactions/42",
        expect.objectContaining({ account_id: 7 }),
      );
    });
  });
});