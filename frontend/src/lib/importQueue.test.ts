import { describe, expect, it } from "vitest";

import type {
  Category,
  DocumentPreview,
  ImportPreview,
  ImportPreviewRow,
} from "@/types";
import {
  MAX_CSV_CHARS,
  MAX_SCAN_FILES,
  categoryUsageLine,
  csvIsClean,
  defaultCsvAccount,
  defaultReplacementName,
  documentIsClean,
  emptyScanHint,
  isIgnoredScanPath,
  itemKey,
  classifyScanPath,
  missingFromQueue,
  planScan,
  queueStatusLabel,
  scanSummary,
  walkDroppedEntries,
} from "./importQueue";
import type { EntryLike, ScanFileLike } from "./importQueue";

function file(path: string, overrides: Partial<ScanFileLike> = {}): ScanFileLike {
  return { path, size: 100, lastModified: 1_000, ...overrides };
}

function documentPreview(
  overrides: Partial<DocumentPreview> = {},
): DocumentPreview {
  return {
    kind: "w2",
    filename: "w2.pdf",
    source: "pdf-text-layer",
    page_count: 1,
    duplicate: false,
    duplicate_of: null,
    warnings: [],
    fields: {},
    ocr_confidence: null,
    ...overrides,
  };
}

function previewRow(
  overrides: Partial<ImportPreviewRow> = {},
): ImportPreviewRow {
  return {
    line: 1,
    date: "2026-01-15",
    description: "Coffee shop",
    amount: "-4.50",
    category: "Coffee",
    category_source: "bank",
    bank_category: null,
    bucket: null,
    leg: null,
    leg_partner_line: null,
    source_id: null,
    duplicate: false,
    errors: [],
    ...overrides,
  };
}

function csvPreview(
  rows: ImportPreviewRow[],
): ImportPreview {
  return {
    columns: ["Date", "Description", "Amount", "Category"],
    mapping: {
      date: "Date",
      description: "Description",
      amount: "Amount",
      debit: null,
      credit: null,
      category: "Category",
    },
    rows,
    warnings: [],
    total_rows: rows.length,
    valid_rows: rows.filter(
      (row) => row.errors.length === 0 && !row.duplicate,
    ).length,
    duplicate_rows: rows.filter((row) => row.duplicate).length,
    invalid_rows: rows.filter((row) => row.errors.length > 0).length,
    new_category_rows: rows.filter(
      (row) =>
        row.errors.length === 0 &&
        !row.duplicate &&
        row.category_source === "new",
    ).length,
    account_match: null,
  };
}

describe("classification constants", () => {
  it("matches the spec caps", () => {
    expect(MAX_SCAN_FILES).toBe(40);
    expect(MAX_CSV_CHARS).toBe(2_000_000);
  });
});

describe("isIgnoredScanPath", () => {
  it("ignores dot-prefixed segments (hidden files and dirs)", () => {
    expect(isIgnoredScanPath(".DS_Store")).toBe(true);
    expect(isIgnoredScanPath(".hidden/statement.pdf")).toBe(true);
    expect(isIgnoredScanPath("folder/.hidden/statement.pdf")).toBe(true);
  });

  it("ignores __MACOSX segments and AppleDouble names", () => {
    expect(isIgnoredScanPath("__MACOSX/statement.pdf")).toBe(true);
    expect(isIgnoredScanPath("zip/__MACOSX/._statement.pdf")).toBe(true);
    expect(isIgnoredScanPath("._statement.pdf")).toBe(true);
  });

  it("ignores Thumbs.db and desktop.ini case-insensitively", () => {
    expect(isIgnoredScanPath("Thumbs.db")).toBe(true);
    expect(isIgnoredScanPath("folder/THUMBS.DB")).toBe(true);
    expect(isIgnoredScanPath("folder/desktop.ini")).toBe(true);
  });

  it("keeps ordinary paths", () => {
    expect(isIgnoredScanPath("statements/eStmt_2026.pdf")).toBe(false);
    expect(isIgnoredScanPath("Capital One export.csv")).toBe(false);
  });
});

describe("classifyScanPath", () => {
  it("maps pdf/txt to the document pipeline", () => {
    expect(classifyScanPath("a.pdf")).toBe("document");
    expect(classifyScanPath("a.TXT")).toBe("document");
    expect(classifyScanPath("nested/monthly.txt")).toBe("document");
  });

  it("maps csv to the csv pipeline", () => {
    expect(classifyScanPath("downloads.csv")).toBe("csv");
  });

  it("returns null for anything else", () => {
    expect(classifyScanPath("notes.md")).toBeNull();
    expect(classifyScanPath("image.png")).toBeNull();
    expect(classifyScanPath("no-extension")).toBeNull();
  });
});

describe("planScan", () => {
  it("classifies, drops ignored paths, and sorts by path ascending", () => {
    const plan = planScan([
      file("b.csv"),
      file(".DS_Store"),
      file("a.pdf"),
      file("README.md"),
      file("__MACOSX/a.pdf"),
      file("sub/z.txt"),
      file("sub/a.csv"),
    ]);
    expect(plan.entries.map((entry) => entry.path)).toEqual([
      "a.pdf",
      "b.csv",
      "sub/a.csv",
      "sub/z.txt",
    ]);
    expect(plan.entries[0]?.pipeline).toBe("document");
    expect(plan.entries[1]?.pipeline).toBe("csv");
    expect(plan.skipped).toEqual([
      { path: ".DS_Store", reason: "hidden" },
      { path: "README.md", reason: "unsupported" },
      { path: "__MACOSX/a.pdf", reason: "hidden" },
    ]);
    expect(plan.truncated).toBe(0);
  });

  it("caps at MAX_SCAN_FILES and counts the tail as truncated", () => {
    const files = Array.from({ length: 47 }, (_unused, index) =>
      file(`statement-${String(index).padStart(3, "0")}.pdf`),
    );
    const plan = planScan(files);
    expect(plan.entries).toHaveLength(MAX_SCAN_FILES);
    expect(plan.truncated).toBe(7);
    // Truncation always cuts the tail of the ascending sort.
    expect(plan.entries.at(-1)?.path).toBe("statement-039.pdf");
  });

  it("carries the pipeline onto every entry", () => {
    const plan = planScan([file("x.csv"), file("y.pdf")]);
    expect(plan.entries.every((entry) => entry.pipeline !== null)).toBe(true);
    expect(plan.entries.map((entry) => entry.pipeline)).toEqual([
      "csv",
      "document",
    ]);
  });
});

describe("itemKey / missingFromQueue", () => {
  it("builds the path|size|lastModified merge key", () => {
    expect(itemKey(file("a.pdf", { size: 7, lastModified: 42 }))).toBe(
      "a.pdf|7|42",
    );
  });

  it("returns only the plan entries whose key is not already queued", () => {
    const plan = planScan([file("a.pdf"), file("b.csv")]);
    const existing = new Set<string>([itemKey(file("a.pdf"))]);
    const missing = missingFromQueue(existing, plan);
    expect(missing.map((entry) => entry.path)).toEqual(["b.csv"]);
  });

  it("treats a changed size or mtime as a new file", () => {
    const plan = planScan([file("a.pdf", { size: 200, lastModified: 5 })]);
    const existing = new Set<string>([itemKey(file("a.pdf"))]);
    expect(missingFromQueue(existing, plan)).toHaveLength(1);
  });
});

describe("defaultCsvAccount", () => {
  it("uses the filename stem (last segment, extension stripped)", () => {
    expect(defaultCsvAccount("navy-checking-2026-11.csv")).toBe(
      "navy-checking-2026-11",
    );
    expect(defaultCsvAccount("exports/2026-12-20_transaction (1).csv")).toBe(
      "2026-12-20_transaction (1)",
    );
  });

  it("returns an empty string for a bare extension path", () => {
    expect(defaultCsvAccount(".csv")).toBe("");
  });
});

describe("documentIsClean", () => {
  it("is clean when there are no duplicates, warnings or low OCR", () => {
    expect(documentIsClean(documentPreview())).toBe(true);
    expect(
      documentIsClean(documentPreview({ ocr_confidence: 60 })),
    ).toBe(true);
  });

  it("is flagged by a duplicate, a warning, or low OCR confidence", () => {
    expect(documentIsClean(documentPreview({ duplicate: true }))).toBe(false);
    expect(
      documentIsClean(
        documentPreview({ duplicate: true, duplicate_of: "w2.pdf" }),
      ),
    ).toBe(false);
    expect(
      documentIsClean(documentPreview({ warnings: ["Low confidence OCR page."] })),
    ).toBe(false);
    expect(
      documentIsClean(documentPreview({ ocr_confidence: 59.9 })),
    ).toBe(false);
  });

  it("requires at least one error-free row for bank statements", () => {
    const withRows = (
      rows: Array<{ errors: string[]; duplicate?: boolean }>,
    ): DocumentPreview =>
      documentPreview({
        kind: "bank_statement",
        fields: {
          rows: rows.map(() => ({
            date: "2026-01-05",
            description: "ACH",
            amount: "-10.00",
          })),
          rows_status: rows,
        },
      });
    expect(documentIsClean(withRows([{ errors: [] }]))).toBe(true);
    // Row-level duplicates are fine — the commit dedupes them.
    expect(
      documentIsClean(withRows([{ errors: [], duplicate: true }])),
    ).toBe(true);
    expect(documentIsClean(withRows([{ errors: ["Bad date"] }]))).toBe(false);
    // No rows at all (malformed payload) fails the bank-statement rule.
    expect(documentIsClean(documentPreview({ kind: "bank_statement" }))).toBe(
      false,
    );
  });
});

describe("csvIsClean", () => {
  it("is clean with resolved, error-free, non-duplicate rows", () => {
    expect(
      csvIsClean(
        csvPreview([
          previewRow(),
          previewRow({ line: 2, duplicate: true }),
        ]),
      ),
    ).toBe(true);
  });

  it("is flagged by an invalid row", () => {
    expect(
      csvIsClean(
        csvPreview([
          previewRow(),
          previewRow({ line: 2, errors: ["Missing date"] }),
        ]),
      ),
    ).toBe(false);
  });

  it("is flagged by a fallback (needs review) row", () => {
    expect(
      csvIsClean(
        csvPreview([
          previewRow({
            category: "Other Expenses",
            category_source: "fallback",
            bank_category: null,
    bucket: null,
    leg: null,
    leg_partner_line: null,
    source_id: null,
          }),
        ]),
      ),
    ).toBe(false);
  });

  it("is flagged when nothing is committable (all duplicates)", () => {
    expect(
      csvIsClean(
        csvPreview([
          previewRow({ duplicate: true }),
          previewRow({ line: 2, duplicate: true }),
        ]),
      ),
    ).toBe(false);
  });

  it("is flagged when a proposed-new category row needs a decision", () => {
    expect(
      csvIsClean(
        csvPreview([
          previewRow({ category: "Merchandise", category_source: "new" }),
        ]),
      ),
    ).toBe(false);
  });
});

describe("scanSummary", () => {
  it("reports queued, skipped and truncated counts", () => {
    const plan = planScan([
      file("a.pdf"),
      file("README.md"),
      // 40 more documents → 41 entries before the cap → 1 truncated.
      ...Array.from({ length: 40 }, (_unused, index) =>
        file(`z-${String(index).padStart(2, "0")}.pdf`),
      ),
    ]);
    const summary = scanSummary(plan, plan.entries.length);
    expect(summary).toContain("40 files queued");
    expect(summary).toContain("1 file skipped");
    expect(summary).toContain("1 file over the 40-file limit");
  });

  it("omits zero-count clauses and singularizes", () => {
    const plan = planScan([file("only.pdf")]);
    expect(scanSummary(plan, 1)).toBe("Scan complete — 1 file queued.");
  });
});

describe("queueStatusLabel", () => {
  it("labels every lifecycle status", () => {
    expect(queueStatusLabel("queued")).toBe("Queued");
    expect(queueStatusLabel("previewing")).toBe("Extracting…");
    expect(queueStatusLabel("review")).toBe("Review");
    expect(queueStatusLabel("processing")).toBe("Processing…");
    expect(queueStatusLabel("processed")).toBe("Processed");
    expect(queueStatusLabel("error")).toBe("Error");
    expect(queueStatusLabel("committing")).toBe("Committing…");
    expect(queueStatusLabel("committed")).toBe("Committed");
  });
});

/* -------------------------------------------------------------------------- */
/* walkDroppedEntries — fake FileSystemEntry-shaped objects                    */
/* -------------------------------------------------------------------------- */

function fakeFile(name: string, contents = "x"): EntryLike {
  const jsFile = new File([contents], name, { type: "text/plain" });
  return {
    isFile: true,
    isDirectory: false,
    name,
    file: (success) => success(jsFile),
  };
}

function fakeDirectory(
  name: string,
  children: EntryLike[],
): EntryLike {
  return {
    isFile: false,
    isDirectory: true,
    name,
    // The real reader hands out chunks; one full chunk then an empty one.
    createReader: () => ({
      readEntries: (cb) => {
        if (children.length === 0) {
          cb([]);
          return;
        }
        const chunk = children.splice(0, children.length);
        cb(chunk);
      },
    }),
  };
}

describe("walkDroppedEntries", () => {
  it("walks a single file with an empty prefix", async () => {
    const walked = await walkDroppedEntries(fakeFile("a.txt"), "");
    expect(walked.map((entry) => entry.path)).toEqual(["a.txt"]);
    expect(walked[0]?.file).toBeInstanceOf(File);
  });

  it("recursively walks directories with prefixed relative paths", async () => {
    const root = fakeDirectory("dropped", [
      fakeFile("top.csv"),
      fakeDirectory("nested", [
        fakeFile("inner.pdf"),
        fakeDirectory("deeper", [fakeFile("deep.txt")]),
      ]),
    ]);
    const walked = await walkDroppedEntries(root, "prefix");
    expect(walked.map((entry) => entry.path)).toEqual([
      "prefix/dropped/top.csv",
      "prefix/dropped/nested/inner.pdf",
      "prefix/dropped/nested/deeper/deep.txt",
    ]);
  });

  it("skips files whose accessor errors", async () => {
    const broken: EntryLike = {
      isFile: true,
      isDirectory: false,
      name: "broken.pdf",
      file: (_success, error) => error(new Error("nope")),
    };
    const walked = await walkDroppedEntries(broken, "");
    expect(walked).toEqual([]);
  });

  it("reads every chunk of a large directory", async () => {
    let handedOut = false;
    const readerChunks: EntryLike[][] = [[fakeFile("one.txt")], [fakeFile("two.txt")], []];
    let call = 0;
    const directory: EntryLike = {
      isFile: false,
      isDirectory: true,
      name: "dir",
      createReader: () => ({
        readEntries: (cb) => {
          if (call === 0) handedOut = true;
          const chunk = readerChunks[call] ?? [];
          call += 1;
          cb(chunk);
        },
      }),
    };
    const walked = await walkDroppedEntries(directory, "");
    expect(handedOut).toBe(true);
    expect(walked.map((entry) => entry.path)).toEqual(["dir/one.txt", "dir/two.txt"]);
  });

  it("returns nothing for an empty directory", async () => {
    const walked = await walkDroppedEntries(fakeDirectory("empty", []), "");
    expect(walked).toEqual([]);
  });
});
/* -------------------------------------------------------------------------- */
/* Category usage copy + empty-scan hint                                       */
/* -------------------------------------------------------------------------- */

function categoryFixture(name: string, usageCount = 0): Category {
  return {
    id: name.length,
    name,
    description: "",
    is_income: false,
    parent_category: null,
    usage_count: usageCount,
  };
}

describe("categoryUsageLine", () => {
  it("labels zero usages as Unused", () => {
    expect(categoryUsageLine(0)).toBe("Unused");
  });

  it("singularizes a single row", () => {
    expect(categoryUsageLine(1)).toBe("1 row");
  });

  it("pluralizes multiples", () => {
    expect(categoryUsageLine(2)).toBe("2 rows");
    expect(categoryUsageLine(47)).toBe("47 rows");
  });
});

describe("defaultReplacementName", () => {
  it("prefers the Uncategorized category when it exists", () => {
    const categories = [
      categoryFixture("Housing"),
      categoryFixture("Uncategorized"),
    ];
    expect(
      defaultReplacementName(categories, categoryFixture("Food & Dining")),
    ).toBe("Uncategorized");
  });

  it("falls back to the deleted category when Uncategorized is absent", () => {
    const deleted = categoryFixture("Food & Dining");
    expect(defaultReplacementName([categoryFixture("Housing")], deleted)).toBe(
      "Food & Dining",
    );
    expect(defaultReplacementName([], deleted)).toBe("Food & Dining");
  });
});

describe("emptyScanHint", () => {
  it("points at the accepted extensions", () => {
    expect(emptyScanHint()).toBe(
      "No importable files found — statement PDFs, .txt and .csv only.",
    );
  });
});
