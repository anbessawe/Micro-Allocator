import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { BindBatchesCard } from "@/components/banking/BindBatchesCard";
import { api } from "@/lib/api";
import type { Account, ImportBatch } from "@/types";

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
  id: 1,
  institution: "Navy Federal Credit Union",
  kind: "checking",
  account_number: "334028955110",
  label: "NFCU Checking",
  is_asset: true,
  interest_rate_percent: null,
  lender: "",
  loan_number: "",
  notes: "",
  transaction_count: 0,
  created_at: "2026-01-01T00:00:00",
  updated_at: "2026-01-01T00:00:00",
};

function batch(overrides: Partial<ImportBatch> = {}): ImportBatch {
  return {
    id: 7,
    created_at: "2026-02-10T12:00:00+00:00",
    source_kind: "csv",
    filename: "jan.csv",
    account: "checking",
    source_label: "CSV Import",
    transaction_count: 2,
    reverted_at: null,
    unbound_count: 2,
    document_import_id: null,
    ...overrides,
  };
}

function stub(options: {
  batches?: ImportBatch[];
  accounts?: Account[];
  bindResult?: { bound: number; account_id: number };
  bindError?: Error;
}) {
  vi.mocked(api.get).mockImplementation((path: string) => {
    if (path === "/api/imports/batches") {
      return Promise.resolve(options.batches ?? [batch()]);
    }
    if (path === "/api/accounts") {
      return Promise.resolve({ accounts: options.accounts ?? [ACCOUNT] });
    }
    return Promise.resolve([]);
  });
  vi.mocked(api.post).mockImplementation(
    (path: string): Promise<unknown> => {
      if (path === "/api/accounts/bind") {
        return options.bindError !== undefined
          ? Promise.reject(options.bindError)
          : Promise.resolve(
              options.bindResult ?? { bound: 2, account_id: ACCOUNT.id },
            );
      }
      return Promise.resolve({});
    },
  );
}

describe("BindBatchesCard", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("lists batches with unbound rows and hides bound/reverted ones", async () => {
    stub({
      batches: [
        batch({ id: 1, filename: "unbound.csv", unbound_count: 3 }),
        batch({ id: 2, filename: "bound.csv", unbound_count: 0 }),
        batch({
          id: 3,
          filename: "reverted.csv",
          unbound_count: 2,
          reverted_at: "2026-02-11T00:00:00+00:00",
        }),
      ],
    });
    render(<BindBatchesCard />);
    await waitFor(() => {
      expect(screen.getByText("unbound.csv")).toBeInTheDocument();
    });
    expect(screen.getByText(/3 unbound transactions/)).toBeInTheDocument();
    expect(screen.queryByText("bound.csv")).not.toBeInTheDocument();
    expect(screen.queryByText("reverted.csv")).not.toBeInTheDocument();
  });

  it("shows the nothing-to-bind state when every batch is bound", async () => {
    stub({ batches: [batch({ unbound_count: 0 })] });
    render(<BindBatchesCard />);
    await waitFor(() => {
      expect(
        screen.getByText(/Nothing to bind/),
      ).toBeInTheDocument();
    });
  });

  it("prompts to add an account when none exist", async () => {
    stub({ accounts: [] });
    render(<BindBatchesCard />);
    await waitFor(() => {
      expect(screen.getByText(/No accounts yet/)).toBeInTheDocument();
    });
    // The Bind button is disabled without an account.
    expect(screen.getByRole("button", { name: /^Bind$/ })).toBeDisabled();
  });

  it("posts the bind with the chosen account + batch id", async () => {
    stub({});
    render(<BindBatchesCard />);
    await waitFor(() => {
      expect(screen.getByText("jan.csv")).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("button", { name: /^Bind$/ }));
    await waitFor(() => {
      expect(api.post).toHaveBeenCalledWith("/api/accounts/bind", {
        account_id: ACCOUNT.id,
        import_batch_id: 7,
      });
    });
  });

  it("shows the error state on a batches load failure", async () => {
    vi.mocked(api.get).mockImplementation((path: string) =>
      path === "/api/imports/batches"
        ? Promise.reject(new Error("Could not load batches."))
        : Promise.resolve({ accounts: [ACCOUNT] }),
    );
    vi.mocked(api.post).mockResolvedValue({});
    render(<BindBatchesCard />);
    await waitFor(() => {
      expect(screen.getByText("Could not load batches.")).toBeInTheDocument();
    });
  });
});