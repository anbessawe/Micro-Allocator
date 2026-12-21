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

function stubApiGet(overrides: Record<string, unknown> = {}) {
  const responses: Record<string, unknown> = {
    "/api/incomes/sources": SOURCES,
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