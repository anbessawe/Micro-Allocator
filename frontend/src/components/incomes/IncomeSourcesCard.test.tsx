import { render, screen, waitFor } from "@testing-library/react";
import { fireEvent } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  AllocationVocabularyCard,
  IncomeSourcesCard,
} from "@/components/incomes/IncomeSourcesCard";
import { api } from "@/lib/api";
import type {
  AllocationVocabularyResponse,
  IncomeSourceSuggestionsResponse,
  IncomeSourcesResponse,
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

const SOURCES: IncomeSourcesResponse = {
  sources: [
    {
      id: 1,
      name: "ACME Corp",
      kind: "w2_employer",
      notes: "Primary employer",
      created_at: "2026-01-01T00:00:00",
      updated_at: "2026-01-01T00:00:00",
    },
    {
      id: 2,
      name: "Mom",
      kind: "personal",
      notes: "",
      created_at: "2026-01-01T00:00:00",
      updated_at: "2026-01-01T00:00:00",
    },
  ],
};

const VOCABULARY: AllocationVocabularyResponse = {
  allocations: ["401k", "Healthcare", "Taxes"],
};

const SUGGESTIONS: IncomeSourceSuggestionsResponse = {
  suggestions: [
    {
      name: "Assurecare",
      kind: "w2_employer",
      row_count: 21,
      amount: "73899.68",
      examples: ["Deposit - ACH Paid From 81581 Assurecare Payroll 01Afd1"],
      bind_needles: ["ASSURECARE"],
      existing_source_id: null,
    },
    {
      name: "Dividend",
      kind: "investments",
      row_count: 10,
      amount: "451.00",
      examples: ["Dividend"],
      bind_needles: ["DIVIDEND"],
      existing_source_id: 7,
    },
  ],
};

function stubApiGet(overrides: Record<string, unknown> = {}) {
  const responses: Record<string, unknown> = {
    "/api/incomes/sources": SOURCES,
    "/api/incomes/sources/suggestions": SUGGESTIONS,
    "/api/incomes/allocations": VOCABULARY,
    ...overrides,
  };
  vi.mocked(api.get).mockImplementation(((path: string) =>
    responses[path] instanceof Error
      ? Promise.reject(responses[path])
      : Promise.resolve(responses[path])) as typeof api.get);
}

describe("IncomeSourcesCard", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("renders the sources grouped by kind once loaded", async () => {
    stubApiGet();
    render(<IncomeSourcesCard />);

    await waitFor(() => {
      expect(screen.getByText("Income sources")).toBeInTheDocument();
      expect(screen.getByText("ACME Corp")).toBeInTheDocument();
      expect(screen.getByText("Mom")).toBeInTheDocument();
      // The kind group headers render (the kind Select also carries the
      // label, so count occurrences instead of a single match).
      expect(screen.getAllByText("W-2 employer").length).toBeGreaterThanOrEqual(2);
      expect(screen.getAllByText("Personal").length).toBeGreaterThanOrEqual(2);
    });
    expect(api.get).toHaveBeenCalledWith("/api/incomes/sources");
  });

  it("adds a source through the form", async () => {
    stubApiGet();
    render(<IncomeSourcesCard />);
    await waitFor(() => {
      expect(screen.getByText("ACME Corp")).toBeInTheDocument();
    });

    vi.mocked(api.post).mockResolvedValue({ id: 3 } as never);
    fireEvent.change(screen.getByLabelText("Source name"), { target: { value: "Beta Inc" } });
    fireEvent.click(screen.getByRole("button", { name: /add source/i }));

    await waitFor(() => {
      expect(api.post).toHaveBeenCalledWith("/api/incomes/sources", {
        name: "Beta Inc",
        kind: "w2_employer",
        notes: "",
      });
    });
  });

  it("shows the empty state when there are no sources", async () => {
    stubApiGet({ "/api/incomes/sources": { sources: [] } });
    render(<IncomeSourcesCard />);

    await waitFor(() => {
      expect(
        screen.getByText("No income sources yet"),
      ).toBeInTheDocument();
    });
  });

  it("shows the error state when the fetch fails", async () => {
    stubApiGet({ "/api/incomes/sources": new Error("Sources blew up") });
    render(<IncomeSourcesCard />);

    await waitFor(() => {
      expect(screen.getByText("Sources blew up")).toBeInTheDocument();
    });
  });

  it("renders the unassigned-income source proposals (§12.7zk)", async () => {
    stubApiGet();
    render(<IncomeSourcesCard />);

    await waitFor(() => {
      expect(
        screen.getByText("Suggested sources for unassigned income"),
      ).toBeInTheDocument();
      expect(screen.getByText("Assurecare")).toBeInTheDocument();
      expect(screen.getByText("Dividend")).toBeInTheDocument();
      // The row/amount context + the kind badge.
      expect(screen.getByText(/21 rows · \$73,899\.68/)).toBeInTheDocument();
      expect(screen.getByText(/10 rows · \$451\.00/)).toBeInTheDocument();
      expect(screen.getAllByText("Investments").length).toBeGreaterThanOrEqual(2);
      // The family that matches an existing source is flagged.
      expect(screen.getByText(/source exists/)).toBeInTheDocument();
    });
    expect(api.get).toHaveBeenCalledWith("/api/incomes/sources/suggestions");
  });

  it("accepts a proposal: creates the source then binds the family's rows", async () => {
    stubApiGet();
    render(<IncomeSourcesCard />);
    await waitFor(() => {
      expect(screen.getByText("Assurecare")).toBeInTheDocument();
    });

    vi.mocked(api.post).mockResolvedValue({ id: 9, name: "Assurecare" } as never);
    vi.mocked(api.put).mockResolvedValue({
      bound: 21,
      message: "21 transactions bound to the source",
    } as never);
    // The first accept button is Assurecare's (largest family first).
    fireEvent.click(
      screen.getAllByRole("button", { name: /accept & bind/i })[0],
    );

    await waitFor(() => {
      expect(api.post).toHaveBeenCalledWith("/api/incomes/sources", {
        name: "Assurecare",
        kind: "w2_employer",
        notes: "",
      });
      expect(api.put).toHaveBeenCalledWith("/api/incomes/sources/9/bind", {
        description_contains: "ASSURECARE",
      });
    });
    // Both lists reload so the accepted family disappears.
    await waitFor(() => {
      expect(api.get).toHaveBeenCalledWith("/api/incomes/sources/suggestions");
    });
  });

  it("accepts a proposal whose source already exists — binds, no create", async () => {
    stubApiGet();
    render(<IncomeSourcesCard />);
    await waitFor(() => {
      expect(screen.getByText("Dividend")).toBeInTheDocument();
    });

    vi.mocked(api.put).mockResolvedValue({
      bound: 10,
      message: "10 transactions bound to the source",
    } as never);
    // Click the Dividend accept button (the second one).
    const acceptButtons = screen.getAllByRole("button", { name: /accept & bind/i });
    fireEvent.click(acceptButtons[1]);

    await waitFor(() => {
      // No create — the family already carries existing_source_id 7.
      expect(api.post).not.toHaveBeenCalled();
      expect(api.put).toHaveBeenCalledWith("/api/incomes/sources/7/bind", {
        description_contains: "DIVIDEND",
      });
    });
  });

  it("recovers from a duplicate-name 409 on accept", async () => {
    stubApiGet();
    render(<IncomeSourcesCard />);
    await waitFor(() => {
      expect(screen.getByText("Assurecare")).toBeInTheDocument();
    });

    // The create 409s (a same-named source appeared in the meantime),
    // then the re-fetch finds it and the bind proceeds.
    vi.mocked(api.post).mockRejectedValue(new Error("already exists") as never);
    const withAssurecare: IncomeSourcesResponse = {
      sources: [
        ...SOURCES.sources,
        {
          id: 12,
          name: "assurecare",
          kind: "w2_employer",
          notes: "",
          created_at: "2026-01-01T00:00:00",
          updated_at: "2026-01-01T00:00:00",
        },
      ],
    };
    stubApiGet({ "/api/incomes/sources": withAssurecare });
    vi.mocked(api.put).mockResolvedValue({
      bound: 21,
      message: "21 transactions bound to the source",
    } as never);
    // The first accept button is Assurecare's (largest family first).
    fireEvent.click(
      screen.getAllByRole("button", { name: /accept & bind/i })[0],
    );

    await waitFor(() => {
      expect(api.put).toHaveBeenCalledWith("/api/incomes/sources/12/bind", {
        description_contains: "ASSURECARE",
      });
    });
  });
});

describe("AllocationVocabularyCard", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("renders the vocabulary badges once loaded", async () => {
    stubApiGet();
    render(<AllocationVocabularyCard />);

    await waitFor(() => {
      expect(
        screen.getByText("Allocation vocabulary"),
      ).toBeInTheDocument();
      expect(screen.getByText("401k")).toBeInTheDocument();
      expect(screen.getByText("Healthcare")).toBeInTheDocument();
      expect(screen.getByText("Taxes")).toBeInTheDocument();
    });
    expect(api.get).toHaveBeenCalledWith("/api/incomes/allocations");
  });

  it("removes an allocation through its badge button", async () => {
    stubApiGet();
    render(<AllocationVocabularyCard />);
    await waitFor(() => {
      expect(screen.getByText("401k")).toBeInTheDocument();
    });

    vi.mocked(api.delete).mockResolvedValue({
      allocations: ["Healthcare", "Taxes"],
    } as never);
    fireEvent.click(screen.getByLabelText("Remove 401k"));

    await waitFor(() => {
      expect(api.delete).toHaveBeenCalledWith(
        "/api/incomes/allocations/401k",
      );
    });
  });

  it("shows the error state when the fetch fails", async () => {
    stubApiGet({ "/api/incomes/allocations": new Error("Vocab blew up") });
    render(<AllocationVocabularyCard />);

    await waitFor(() => {
      expect(screen.getByText("Vocab blew up")).toBeInTheDocument();
    });
  });
});