import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { DocumentUploadCard } from "@/components/imports/DocumentUploadCard";
import { api } from "@/lib/api";
import type { DocumentPreview } from "@/types";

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

function preview(overrides: Partial<DocumentPreview> = {}): DocumentPreview {
  return {
    kind: "w2",
    filename: "w2.pdf",
    source: "pdf-ocr",
    page_count: 1,
    duplicate: false,
    duplicate_of: null,
    warnings: [],
    fields: {},
    ocr_confidence: 91.5,
    ...overrides,
  };
}

function renderCard() {
  return render(
    <DocumentUploadCard
      kind="w2"
      title="Import W-2 (PDF or text)"
      description="Upload a W-2 to extract its boxes."
    />,
  );
}

function fileInput(container: HTMLElement): HTMLInputElement {
  const input = container.querySelector<HTMLInputElement>(
    'input[type="file"]',
  );
  if (!input) throw new Error("No file input rendered");
  return input;
}

/** jsdom's File lacks ``text()``; the card reads text uploads with it. */
function textFile(name: string, contents: string): File {
  const file = new File([contents], name, { type: "text/plain" });
  Object.defineProperty(file, "text", {
    value: () => Promise.resolve(contents),
  });
  return file;
}

/**
 * Attach the file, then wait for the card's async read to finish (the card
 * shows "Loaded <name>" and enables Preview only once the read resolves —
 * without this wait the Preview click below lands on a disabled button).
 */
async function selectFile(
  container: HTMLElement,
  file: File,
): Promise<void> {
  fireEvent.change(fileInput(container), { target: { files: [file] } });
  await waitFor(() => {
    expect(screen.getByText(`Loaded ${file.name}`)).toBeInTheDocument();
  });
}

describe("DocumentUploadCard editable fields (§11.5a/§11.5b)", () => {
  const W2_PREVIEW_FIELDS: Record<string, unknown> = {
    employer: "ACME ROBOTICS INC",
    ein: "12-3456789",
    tax_year: 2025,
    state: "GA",
    box1_wages: "85000.00",
    box2_federal_withheld: "12000.00",
    box3_ss_wages: "85000.00",
    box4_ss_tax: "5270.00",
    box5_medicare_wages: "85000.00",
    box6_medicare_tax: "1232.50",
    box16_state_wages: "85000.00",
    box17_state_tax: "3400.00",
  };

  async function previewedCard(): Promise<HTMLElement> {
    vi.mocked(api.post).mockResolvedValue(
      preview({ fields: W2_PREVIEW_FIELDS }),
    );
    vi.mocked(api.post).mockClear();
    const { container } = renderCard();
    await selectFile(container, textFile("w2.txt", "W-2 text"));
    fireEvent.click(screen.getByRole("button", { name: /Preview/i }));
    await waitFor(() => {
      expect(screen.getByLabelText("Box 1 Wages")).toBeInTheDocument();
    });
    vi.mocked(api.post).mockClear();
    return container;
  }

  it("renders the preview fields as an editable form", async () => {
    await previewedCard();
    expect(screen.getByLabelText("Employer")).toHaveValue("ACME ROBOTICS INC");
    expect(screen.getByLabelText("Box 1 Wages")).toHaveValue("85000.00");
    expect(screen.getByLabelText("Tax year")).toHaveValue("2025");
  });

  it("posts the edited fields on commit", async () => {
    await previewedCard();
    const employer = screen.getByLabelText("Employer");
    fireEvent.change(employer, { target: { value: "ACME CORP" } });
    fireEvent.click(screen.getByRole("button", { name: /Commit/i }));
    await waitFor(() => {
      expect(api.post).toHaveBeenCalledTimes(1);
    });
    const commitBody = vi.mocked(api.post).mock.calls[0]?.[1] as {
      fields?: Record<string, unknown>;
    };
    expect(commitBody.fields?.["employer"]).toBe("ACME CORP");
    expect(commitBody.fields?.["tax_year"]).toBe(2025);
    expect(commitBody.fields?.["box1_wages"]).toBe("85000.00");
  });

  it("blocks commit and shows an error when a whole-number field is invalid", async () => {
    await previewedCard();
    fireEvent.change(screen.getByLabelText("Tax year"), {
      target: { value: "20x25" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Commit/i }));
    await waitFor(() => {
      expect(screen.getByText(/Fix the highlighted fields/i)).toBeInTheDocument();
    });
    // Only the preview call fired — the invalid commit never reached the api
    // (the mock's call count is cleared after the preview to isolate tests).
    expect(api.post).toHaveBeenCalledTimes(0);
  });

  it("masks the EIN and reveals it on toggle", async () => {
    await previewedCard();
    const tinInput = screen.queryByLabelText("EIN");
    expect(tinInput).toBeNull(); // the EIN renders masked, not as an input
    expect(screen.getByText("••••••6789")).toBeInTheDocument();
    const reveal = screen.getByRole("button", { name: "Reveal EIN" });
    fireEvent.click(reveal);
    expect(screen.getByText("12-3456789")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Hide EIN" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Hide EIN" }));
    expect(screen.getByText("••••••6789")).toBeInTheDocument();
  });
});

describe("DocumentUploadCard warnings", () => {
  it("renders every preview warning in the warnings alert", async () => {
    const warnings = [
      "Box 1 wages look low for the stated employer.",
      "Federal withholding missing.",
      "Duplicate of a previously committed W-2.",
    ];
    vi.mocked(api.post).mockResolvedValue(preview({ warnings }));

    const { container } = renderCard();
    await selectFile(container, textFile("w2.txt", "W-2 text"));
    fireEvent.click(screen.getByRole("button", { name: /Preview/i }));

    await waitFor(() => {
      expect(screen.getByText("Preview warnings")).toBeInTheDocument();
    });
    for (const warning of warnings) {
      expect(screen.getByText(warning)).toBeInTheDocument();
    }
  });

  it("keeps unique keys when the same warning text repeats", async () => {
    vi.mocked(api.post).mockResolvedValue(
      preview({
        warnings: ["Low confidence OCR page.", "Low confidence OCR page."],
      }),
    );

    const { container } = renderCard();
    await selectFile(container, textFile("w2.txt", "W-2 text"));
    fireEvent.click(screen.getByRole("button", { name: /Preview/i }));

    await waitFor(() => {
      expect(screen.getByText("Preview warnings")).toBeInTheDocument();
    });
    const items = screen.getAllByText("Low confidence OCR page.");
    expect(items).toHaveLength(2);
  });

  it("hides the warnings alert when the preview has none", async () => {
    vi.mocked(api.post).mockResolvedValue(preview({ warnings: [] }));

    const { container } = renderCard();
    await selectFile(container, textFile("w2.txt", "W-2 text"));
    fireEvent.click(screen.getByRole("button", { name: /Preview/i }));

    await waitFor(() => {
      expect(api.post).toHaveBeenCalled();
    });
    expect(screen.queryByText("Preview warnings")).not.toBeInTheDocument();
  });
});