import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AllTransactionsTab } from "@/pages/banking/AllTransactionsTab";
import { BankingReportTab } from "@/pages/banking/BankingReportTab";
import { firstDataRow } from "@/test/grid";
import { api } from "@/lib/api";
import type {
  AccountsResponse,
  ReconciliationResponse,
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

const ACCOUNTS: AccountsResponse = {
  accounts: [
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
      // §12.7zou: the mortgage counterpart — the transfer fixture's TO
      // side (the Where-to column resolves the paired leg to it).
      id: 2,
      institution: "NFCU",
      kind: "mortgage",
      account_number: "555",
      label: "NFCU Mortgage",
      is_asset: false,
      interest_rate_percent: null,
      lender: "NFCU",
      loan_number: "555",
      notes: "",
      transaction_count: 0,
      created_at: "2026-01-01T00:00:00",
      updated_at: "2026-01-01T00:00:00",
    },
  ],
};

const RECONCILIATION: ReconciliationResponse = {
  deposits: [
    {
      month: "2026-12",
      account_id: 1,
      account_label: "BOA Checking",
      expected: "2500.00",
      actual: "2000.00",
      variance: "-500.00",
    },
  ],
  missing_deposit_count: 0,
  transfers: [
    {
      transfer: {
        id: 7,
        transfer_date: "2026-12-15T00:00:00",
        amount: "300.00",
        from_account_id: 1,
        to_account_id: 1,
        from_label: "BOA Checking",
        to_label: "BOA Checking",
        note: "Transfer to savings",
        partially_bound: false,
      },
      paired: true,
      flag: "",
    },
  ],
  loans: [
    {
      description: "Mortgage payment",
      category: "Mortgage",
      account_label: "BOA Checking",
      account_id: 1,
      expected_monthly: "1850.00",
      matched: 1,
      mismatched: 0,
      unscheduled: 0,
      status: "ok",
    },
  ],
  flagged_transfer_count: 0,
  status: "ok",
};

/**
 * ``api.get`` stub: per-path resolved payloads, or a rejected promise when
 * the stubbed value is an Error.
 */
function stubApiGet(overrides: Record<string, unknown> = {}) {
  const responses: Record<string, unknown> = {
    "/api/accounts": ACCOUNTS,
    // §12.7zvv: the Financial-institution list — the row's stamped FK
    // resolves through it (the grid fetches the entity tier).
    "/api/accounts/institutions": {
      institutions: [
        {
          id: 1,
          canonical_name: "Bank of America",
          aliases: ["BOA"],
          created_at: "2026-01-01T00:00:00",
        },
        {
          id: 2,
          canonical_name: "Navy Federal Credit Union",
          aliases: ["NFCU"],
          created_at: "2026-01-01T00:00:00",
        },
      ],
    },
    "/api/accounts/reconciliation": RECONCILIATION,
    // §12.7zl: the transfer-flow chart's fetch — two months of totals.
    "/api/accounts/transfers/monthly": {
      months: [
        { month: "2026-11", amount: "250.00" },
        { month: "2026-12", amount: "300.00" },
      ],
      total_transfers: "550.00",
    },
    // The transfers ledger needs a row for the transfers card (and its
    // chart) to mount at all. §12.7zou: row id 2 is the fixture leg's
    // pair — checking → the mortgage account (the Where-to column
    // resolves the paired leg to it).
    "/api/accounts/transfers": {
      transfers: [
        {
          id: 2,
          transfer_date: "2026-12-18T00:00:00",
          amount: "483.33",
          from_account_id: 1,
          to_account_id: 2,
          from_label: "BOA Checking",
          to_label: "NFCU Mortgage",
          note: "Mortgage payment",
          partially_bound: false,
        },
        {
          id: 7,
          transfer_date: "2026-12-15T00:00:00",
          amount: "300.00",
          from_account_id: 1,
          to_account_id: 1,
          from_label: "BOA Checking",
          to_label: "BOA Checking",
          note: "Transfer to savings",
          partially_bound: false,
        },
      ],
      total_transfers: "783.33",
      transfer_count: 2,
    },
    // §12.7zxk: the all-transactions card's fetches — the ledger, the
    // categories (the transfer flag drives the destination derivation)
    // and the accounts (the mortgage derivation + the account column).
    "/api/tracker/transactions": [
      {
        id: 1,
        date: "2026-12-20T00:00:00",
        description: "PUBLIX #1777",
        amount: "-20.29",
        category: "Groceries",
        subcategory: "",
        is_child_support: false,
        source: "Statement",
        notes: "",
        account_id: 1,
        source_id: null,
        bucket: "payment",
        // §12.7zvv: the Financial-institution column rides the stamped
        // FK (the grid resolves it through the institutions list).
        financial_institution_id: 1,
        // §12.7zxs: the provenance columns ride the fixtures — the
        // grid renders ID / Imported-from / Audit from them.
        import_batch_id: 7,
        // §12.7zzz14: the destination is SERVER-COMPUTED — the grid's
        // view tabs read it (the grocery row: Payments).
        destination: "Payments",
        created_at: "2026-12-20T08:00:00",
      },
      {
        id: 2,
        date: "2026-12-18T00:00:00",
        description: "PAYMENT FROM CHK 5110",
        amount: "483.33",
        category: "Transfers",
        subcategory: "",
        is_child_support: false,
        source: "Statement",
        notes: "Paired leg",
        account_id: 1,
        source_id: null,
        bucket: "deposit",
        // §12.7zxo: the transfer-category rule is PAIRED-only — this
        // fixture leg carries its pair link so it files under Transfers.
        transfer_pair_id: 2,
        direction: "inflow",
        financial_institution_id: 1,
        import_batch_id: 7,
        // §12.7zzz14: the paired leg files under Transfers (the pair
        // link wins over every other signal).
        destination: "Transfers",
        created_at: "2026-12-18T08:00:00",
      },
    ],
    "/api/tracker/categories": [
      { id: 1, name: "Groceries", description: "", is_income: false },
      { id: 2, name: "Transfers", description: "", is_income: false, is_transfer: true },
      { id: 3, name: "Other Income", description: "", is_income: true },
    ],
    // §12.7zxm: the Income-source column's fetch — the seeded Refund
    // source rides it.
    "/api/incomes/sources": {
      sources: [
        {
          id: 9,
          name: "Refund",
          kind: "refund",
          notes: "",
          created_at: "2026-12-20T00:00:00",
          updated_at: "2026-12-20T00:00:00",
        },
      ],
    },
    // §12.7zxs: the Batch column's fetch — the batch the fixtures'
    // import_batch_id points at.
    "/api/imports/batches": [
      {
        id: 7,
        created_at: "2026-12-18T08:00:00",
        source_kind: "statement",
        filename: "statement_45.pdf",
        account: "checking",
        source_label: "Statement Import",
        transaction_count: 2,
        reverted_at: null,
        unbound_count: 0,
        document_import_id: null,
      },
    ],
    ...overrides,
  };
  vi.mocked(api.get).mockImplementation(((path: string) =>
    responses[path] instanceof Error
      ? Promise.reject(responses[path])
      : Promise.resolve(responses[path])) as typeof api.get);
}

describe("BankingReportTab", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    // §12.7zzz6: the Group-by choice persists in localStorage — each test
    // starts from the flat view (the storage is cleared; jsdom may lack
    // the API entirely, hence the guard).
    window.localStorage?.clear();
  });

  it("renders the accounts, transfers and reconciliation cards", async () => {
    stubApiGet();
    render(<BankingReportTab />);

    // Under parallel-suite load the async card fetches can exceed the
    // default waitFor timeout; give the card-content assertions a
    // generous window.
    await waitFor(
      () => {
        expect(screen.getByText("Accounts by type")).toBeInTheDocument();
        // The transfers card title — the new "Transfer flow over time"
        // heading also contains "Transfers", so scope to the card title.
        expect(
          screen.getByText("Transfers", { selector: "[data-slot=card-title]" }),
        ).toBeInTheDocument();
        expect(screen.getByText("Reconciliation")).toBeInTheDocument();
        // The reconciliation summary renders the ok badge and the section
        // titles once the reconciliation fetch resolves.
        expect(screen.getByText("All reconciled")).toBeInTheDocument();
        expect(
          screen.getByText("Deposits vs income schedules"),
        ).toBeInTheDocument();
        expect(screen.getByText("Transfer leg accounting")).toBeInTheDocument();
        expect(screen.getByText("Loans vs bound outflows")).toBeInTheDocument();
      },
      { timeout: 4000 },
    );

    // The transfers card fetched the ledger.
    expect(api.get).toHaveBeenCalledWith("/api/accounts/transfers");
    expect(api.get).toHaveBeenCalledWith("/api/accounts/reconciliation");
    // §12.7zxk: the all-transactions grid moved to its OWN tab — the
    // report no longer fetches the full ledger.
    expect(api.get).not.toHaveBeenCalledWith("/api/tracker/transactions");
    // §12.7zl: the transfer-flow chart renders the monthly totals.
    expect(
      screen.getByRole("img", { name: "Monthly transfer totals" }),
    ).toBeInTheDocument();
    expect(screen.getByText("Transfer flow over time")).toBeInTheDocument();
  });

  it("renders the all-transactions grid with destinations, tabs and bulk edits (§12.7zxk)", async () => {
    // §12.7zxk: the grid is its OWN tab now — render the tab component
    // directly (the BankingPage wiring test lives in BankingPage.test).
    stubApiGet();
    vi.mocked(api.put).mockResolvedValue({ id: 1 } as never);
    render(<AllTransactionsTab />);

    await waitFor(
      () => {
        expect(screen.getByText("PUBLIX #1777")).toBeInTheDocument();
      },
      { timeout: 4000 },
    );

    // The destination column: the grocery row goes to Payments, the
    // transfer-category row to Transfers (regardless of its sign).
    const row = firstDataRow();
    const cells = within(row).getAllByRole("cell");
    // §12.7zou/zvu/zvv: index 0 = the selection checkbox; 1 ID, 2 Date,
    // 3 Description, 4 Amount, 5 Account, 6 Account type (§12.7zvu),
    // 7 Account # (§12.7zvv), 8 Financial institution (§12.7zvv),
    // 9 Category, 10 Subcategory, 11 Child support, 12 Source,
    // 13 Income source (§12.7zxm), 14 Bucket, 15 Leg, 16 Bound (the
    // leg's counterpart account — §12.7zvu's rename of "Where to"),
    // 17 Transfer type (§12.7zou), 18 Direction (§12.7zou),
    // 19 Imported from (§12.7zvv's rename of "Batch"), 20 Notes,
    // 21 Audit (§12.7zvv's rename of "Recorded"), 22 "Goes to", 23 Edit.
    // §12.7zzy: the "Goes to" column is the BOUND-ACCOUNT NAME (the
    // user's ask: "the goes to shows us the account name for example
    // capital one") — the row binds the BOA Checking fixture account, so
    // the column reads its display name; the VIEW TABS below keep the
    // world-based tallies (Payments (1)).
    expect(cells[22]?.textContent).toBe("BOA Checking");
    // §12.7zxm: the Income-source column shows "—" for an unbound row
    // (and the seeded source's name for a bound one).
    expect(cells[13]?.textContent).toBe("—");
    // §12.7zxs: the provenance columns — the ID column carries the row's
    // database id, the Imported-from column the batch's filename (joined
    // from import_batch_id), the Notes column the row's notes, the Leg
    // column the transfer pairing state.
    expect(cells[1]?.textContent).toBe("1");
    expect(cells[19]?.textContent).toBe("statement_45.pdf");
    expect(cells[20]?.textContent).toBe("—");
    expect(cells[15]?.textContent).toBe("—");
    // §12.7zou: the grocery row — a non-transfer row: "Payment" type,
    // an Outflow direction (negative amount).
    expect(cells[17]?.textContent).toBe("Payment");
    expect(cells[18]?.textContent).toBe("Outflow");
    // §12.7zvu: the Account-type column shows the bound account's kind
    // in human words (the fixture row binds the checking account).
    expect(cells[6]?.textContent).toBe("Checking");
    // §12.7zvv: the Account-number column carries the account number the
    // import identified (the bound account's number).
    expect(cells[7]?.textContent).toBe("334028955110");
    // §12.7zvv: the Financial-institution column shows the row's stamped
    // institution (the fixture's FK resolves through the institutions
    // list to "Bank of America").
    expect(cells[8]?.textContent).toBe("Bank of America");
    // §12.7zvv: the Audit column reads "Imported <created_at>" for a
    // fresh row (no updated_at on the fixture).
    expect(cells[21]?.textContent).toContain("Imported");
    const secondRow = screen.getByText("PAYMENT FROM CHK 5110").closest("tr");
    expect(secondRow).not.toBeNull();
    const secondCells = within(secondRow as HTMLElement).getAllByRole("cell");
    // §12.7zzy: the paired transfer row's "Goes to" is ALSO the
    // bound-account name (the same row's binding), not the tab.
    expect(secondCells[22]?.textContent).toBe("BOA Checking");
    // The transfer-category row's Leg column reads Paired (its
    // transfer_pair_id is set).
    expect(secondCells[15]?.textContent).toBe("Paired");
    expect(secondCells[20]?.textContent).toBe("Paired leg");
    // §12.7zou: the transfer row — "Transfer" type, an Inflow direction
    // (positive amount), and its Bound column resolves the paired leg
    // to the Transfer's counterpart side (the mortgage account).
    expect(secondCells[17]?.textContent).toBe("Transfer");
    expect(secondCells[18]?.textContent).toBe("Inflow");
    expect(secondCells[16]?.textContent).toBe("BOA Checking");
    // §12.7zvu: the transfer row's account type is the checking kind.
    expect(secondCells[6]?.textContent).toBe("Checking");
    // §12.7zvv: the transfer row's institution + account number.
    expect(secondCells[8]?.textContent).toBe("Bank of America");
    expect(secondCells[7]?.textContent).toBe("334028955110");

    // The view tabs partition the rows: the transfer row destinations as
    // Transfers (one), Incomes zero, Payments the grocery row.
    expect(screen.getByRole("button", { name: "Incomes (0)" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Payments (1)" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Transfers (1)" })).toBeInTheDocument();
    // Switching to Transfers hides the grocery row.
    fireEvent.click(screen.getByRole("button", { name: "Transfers (1)" }));
    await waitFor(() => {
      expect(screen.queryByText("PUBLIX #1777")).toBeNull();
      expect(screen.getByText("PAYMENT FROM CHK 5110")).toBeInTheDocument();
    });

    // Bulk-apply Bucket to the single remaining selected row: one PUT
    // carrying the full-row body with the new bucket.
    fireEvent.click(screen.getByLabelText("Select all rows"));
    fireEvent.click(screen.getByLabelText("Apply Bucket to selected"));
    fireEvent.click(screen.getAllByText("Loan").at(-1) as HTMLElement);
    await waitFor(() => {
      expect(api.put).toHaveBeenCalledTimes(1);
    });
    expect(vi.mocked(api.put).mock.calls[0]?.[0]).toBe(
      "/api/tracker/transactions/2",
    );
    const body = vi.mocked(api.put).mock.calls[0]?.[1] as { bucket: string | null };
    expect(body.bucket).toBe("loan");
  });

  it("narrows the Payments slice with the Regular/Loans/Mortgages sub-chips (§12.7zxm)", async () => {
    stubApiGet({
      "/api/tracker/transactions": [
        {
          id: 1,
          date: "2026-12-20T00:00:00",
          description: "PUBLIX #1777",
          amount: "-20.29",
          category: "Groceries",
          subcategory: "",
          is_child_support: false,
          source: "Statement",
          notes: "",
          account_id: 1,
          source_id: null,
          bucket: "payment",
          // §12.7zzz14: the server-computed destination.
          destination: "Payments",
        },
        {
          id: 2,
          date: "2026-12-19T00:00:00",
          description: "LOAN PAYMENT",
          amount: "-300.00",
          category: "Debt Payments",
          subcategory: "",
          is_child_support: false,
          source: "Statement",
          notes: "",
          account_id: 1,
          source_id: null,
          bucket: "loan",
          // §12.7zzz14: the loan bucket files under Loans.
          destination: "Loans",
        },
      ],
    });
    vi.mocked(api.put).mockResolvedValue({ id: 1 } as never);
    render(<AllTransactionsTab />);

    // The v2 derivation: the grocery row is the ONLY Payments row (the
    // loan-bucketed row files under Loans). The sub-chips ride the same
    // tally and JUMP to their slices.
    await waitFor(
      () => {
        expect(screen.getByRole("button", { name: "Payments (1)" })).toBeInTheDocument();
        expect(screen.getByRole("button", { name: "Loans (1)" })).toBeInTheDocument();
        expect(screen.getByRole("button", { name: "Mortgages (0)" })).toBeInTheDocument();
      },
      { timeout: 4000 },
    );
    fireEvent.click(screen.getByRole("button", { name: "Payments (1)" }));
    // The sub-chip row appears (the tab row also carries "Loans (1)" /
    // "Mortgages (0)" while Payments is active — scope to the chips).
    const chips = screen.getByTestId("payments-subviews");
    expect(within(chips).getByRole("button", { name: "Regular (1)" })).toBeInTheDocument();
    // The Loans chip jumps to the Loans tab (the grocery row drops out).
    fireEvent.click(within(chips).getByRole("button", { name: "Loans (1)" }));
    await waitFor(() => {
      expect(screen.getByText("LOAN PAYMENT")).toBeInTheDocument();
      expect(screen.queryByText("PUBLIX #1777")).toBeNull();
    });
    // Leaving the Payments slice hides the chips.
    fireEvent.click(screen.getByRole("button", { name: "All (2)" }));
    expect(screen.queryByTestId("payments-subviews")).toBeNull();
  });

  it("groups the grid by account type through the Group-by control (§12.7zzz6)", async () => {
    stubApiGet();
    render(<AllTransactionsTab />);

    await waitFor(
      () => {
        expect(screen.getByText("PUBLIX #1777")).toBeInTheDocument();
      },
      { timeout: 4000 },
    );
    // The flat view first: no group headers.
    expect(screen.queryByLabelText(/Collapse|Expand/)).toBeNull();

    // Switch to the Account-type grouping — both fixture rows bind the
    // checking account, so ONE group ("Checking · 2 rows") carries them.
    fireEvent.click(screen.getByLabelText("Group by"));
    fireEvent.click(screen.getAllByText("Account type").at(-1) as HTMLElement);
    await waitFor(() => {
      expect(screen.getByLabelText("Collapse Checking (2 rows)")).toBeInTheDocument();
    });
    // The rows still render under the group header.
    expect(screen.getByText("PUBLIX #1777")).toBeInTheDocument();
    expect(screen.getByText("PAYMENT FROM CHK 5110")).toBeInTheDocument();
    // The choice persists.
    expect(window.localStorage.getItem("banking.all-transactions.group")).toBe(
      "type",
    );
  });

  it("groups the grid by account (the bound account's name) (§12.7zzz6)", async () => {
    stubApiGet();
    render(<AllTransactionsTab />);

    await waitFor(
      () => {
        expect(screen.getByText("PUBLIX #1777")).toBeInTheDocument();
      },
      { timeout: 4000 },
    );

    // Switch to the Account grouping — both rows bind "BOA Checking", so
    // ONE group ("BOA Checking · 2 rows") carries them (the same label
    // the Account / "Goes to" columns render).
    fireEvent.click(screen.getByLabelText("Group by"));
    fireEvent.click(screen.getAllByText("Account").at(-1) as HTMLElement);
    await waitFor(() => {
      expect(
        screen.getByLabelText("Collapse BOA Checking (2 rows)"),
      ).toBeInTheDocument();
    });
    expect(screen.getByText("PUBLIX #1777")).toBeInTheDocument();
    expect(window.localStorage.getItem("banking.all-transactions.group")).toBe(
      "account",
    );

    // Back to None: the flat view returns (no group headers).
    fireEvent.click(screen.getByLabelText("Group by"));
    fireEvent.click(screen.getAllByText("None").at(-1) as HTMLElement);
    await waitFor(() => {
      expect(screen.queryByLabelText(/Collapse|Expand/)).toBeNull();
    });
  });

  it("edits a row's income source through the grid cell (§12.7zxm)", async () => {
    stubApiGet({
      "/api/tracker/transactions": [
        {
          id: 1,
          date: "2026-12-20T00:00:00",
          description: "PURCHASE ADJUSTMENT",
          amount: "12.50",
          category: "Refund",
          subcategory: "",
          is_child_support: false,
          source: "Statement",
          notes: "",
          account_id: 1,
          source_id: 9,
          bucket: "deposit",
        },
      ],
    });
    vi.mocked(api.put).mockResolvedValue({ id: 1 } as never);
    render(<AllTransactionsTab />);

    await waitFor(
      () => {
        expect(screen.getByText("PURCHASE ADJUSTMENT")).toBeInTheDocument();
      },
      { timeout: 4000 },
    );
    expect(api.get).toHaveBeenCalledWith("/api/incomes/sources");
    // The Income-source column shows the bound source's name (the
    // Category column also reads "Refund" — scope to the cell row).
    const row = firstDataRow();
    const cells = within(row).getAllByRole("cell");
    // §12.7zou/zvu/zvv: index 0 = the selection checkbox; 1 ID, 2 Date,
    // 3 Description, 4 Amount, 5 Account, 6 Account type (§12.7zvu),
    // 7 Account # (§12.7zvv), 8 Financial institution (§12.7zvv),
    // 9 Category, 10 Subcategory, 11 Child support, 12 Source,
    // 13 Income source, 14 Bucket, 15 Leg, 16 Bound, 17 Transfer type,
    // 18 Direction, 19 Imported from, 20 Notes, 21 Audit, 22 "Goes to",
    // 23 Edit.
    expect(cells[13]?.textContent).toBe("Refund");

    // Clear the binding through the cell's dropdown ("— none —"): the
    // in-place editor opens on a double-click (§12.7zw-next).
    const incomeCell = cells[13];
    expect(incomeCell).not.toBeNull();
    fireEvent.doubleClick(incomeCell as HTMLElement);
    fireEvent.click(screen.getByLabelText("Edit Income source"));
    fireEvent.click(screen.getAllByText("— none —").at(-1) as HTMLElement);
    await waitFor(() => {
      expect(api.put).toHaveBeenCalledTimes(1);
    });
    expect(vi.mocked(api.put).mock.calls[0]?.[0]).toBe(
      "/api/tracker/transactions/1",
    );
    const body = vi.mocked(api.put).mock.calls[0]?.[1] as { source_id: number | null };
    expect(body.source_id).toBeNull();
  });

  it("flags the reconciliation summary when a transfer is flagged", async () => {
    stubApiGet({
      "/api/accounts/reconciliation": {
        ...RECONCILIATION,
        flagged_transfer_count: 1,
        status: "review",
        transfers: [
          {
            transfer: {
              id: 8,
              transfer_date: "2026-12-15T00:00:00",
              amount: "300.00",
              from_account_id: 1,
              to_account_id: null,
              from_label: "BOA Checking",
              to_label: "",
              note: "Single leg",
              partially_bound: true,
            },
            paired: false,
            flag: "An account side is unbound",
          },
        ],
      },
    });
    render(<BankingReportTab />);

    await waitFor(() => {
      expect(screen.getByText("Reconciliation")).toBeInTheDocument();
      expect(screen.getByText("Needs review")).toBeInTheDocument();
      expect(screen.getByText("1 flagged")).toBeInTheDocument();
    });
  });

  it("shows the error state when the reconciliation fails", async () => {
    stubApiGet({ "/api/accounts/reconciliation": new Error("Recon blew up") });
    render(<BankingReportTab />);

    await waitFor(() => {
      expect(screen.getByText("Something went wrong")).toBeInTheDocument();
    });
    expect(screen.getByText("Recon blew up")).toBeInTheDocument();
  });

  it("counts the missing-deposit months into the deposit-gaps stat", async () => {
    stubApiGet({
      "/api/accounts/reconciliation": {
        ...RECONCILIATION,
        missing_deposit_count: 2,
      },
    });
    render(<BankingReportTab />);

    // Under parallel-suite load the reconciliation fetch can exceed the
    // default waitFor timeout; give the stat-card assertion a generous
    // window (the accounts header renders first, so wait for that).
    await waitFor(
      () => {
        expect(screen.getByText("Deposit gaps")).toBeInTheDocument();
      },
      { timeout: 4000 },
    );
    // One variance row + two missing-deposit months = 3 gaps.
    const gapsCard = screen.getByText("Deposit gaps").closest("div")
      ?.parentElement;
    expect(gapsCard).not.toBeNull();
    expect(gapsCard?.querySelector(".font-mono")?.textContent).toBe("3");
    expect(
      screen.getByText(
        "Months where deposits differ from the schedule — including months with no deposit at all",
      ),
    ).toBeInTheDocument();
  });

  it("opens the transfer edit dialog from a flagged reconciliation row", async () => {
    stubApiGet({
      "/api/accounts/reconciliation": {
        ...RECONCILIATION,
        flagged_transfer_count: 1,
        status: "review",
        transfers: [
          {
            transfer: {
              id: 8,
              transfer_date: "2026-12-15T00:00:00",
              amount: "300.00",
              from_account_id: 1,
              to_account_id: null,
              from_label: "BOA Checking",
              to_label: "",
              note: "Single leg",
              partially_bound: true,
            },
            paired: false,
            flag: "An account side is unbound",
          },
        ],
      },
      "/api/accounts/transfers": {
        transfers: [
          {
            id: 8,
            transfer_date: "2026-12-15T00:00:00",
            amount: "300.00",
            from_account_id: 1,
            to_account_id: null,
            from_label: "BOA Checking",
            to_label: "",
            note: "Single leg",
            partially_bound: true,
          },
        ],
        total_transfers: "300.00",
        transfer_count: 1,
      },
    });
    vi.mocked(api.put).mockResolvedValue({ id: 8 } as never);
    render(<BankingReportTab />);

    await waitFor(() => {
      expect(screen.getByText("Transfer leg accounting")).toBeInTheDocument();
    });
    // The reconciliation grid carries the Edit action; open it.
    fireEvent.click(screen.getAllByRole("button", { name: /Edit transfer/ })[0]);
    await waitFor(() => {
      expect(screen.getByRole("dialog", { name: "Edit transfer" })).toBeInTheDocument();
    });
    // Pre-filled from the row.
    expect(screen.getByLabelText("Note")).toHaveValue("Single leg");
    expect(screen.getByLabelText("Amount")).toHaveValue("300.00");

    // Change the note and save via PUT.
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
  });
});