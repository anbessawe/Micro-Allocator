import { describe, expect, it } from "vitest";

import type {
  ImportBatch,
  ImportPreview,
  ImportPreviewRow,
} from "@/types";
import {
  batchDisplayName,
  batchSourceLabel,
  buildCommitRows,
  fallbackRows,
  importSummary,
  invalidRows,
  revertConfirmMessage,
  revertToastMessage,
} from "./imports";

function previewRow(
  overrides: Partial<ImportPreviewRow> = {},
): ImportPreviewRow {
  return {
    line: 1,
    date: "2025-01-15",
    description: "Coffee shop",
    amount: "-4.50",
    category: "Coffee",
    category_source: "bank",
    duplicate: false,
    errors: [],
    ...overrides,
  };
}

function preview(
  rows: ImportPreviewRow[],
  counts: {
    total_rows?: number;
    valid_rows?: number;
    duplicate_rows?: number;
    invalid_rows?: number;
  } = {},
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
    total_rows: counts.total_rows ?? rows.length,
    valid_rows: counts.valid_rows ?? rows.filter(
      (row) => row.errors.length === 0 && !row.duplicate,
    ).length,
    duplicate_rows: counts.duplicate_rows ?? rows.filter(
      (row) => row.duplicate,
    ).length,
    invalid_rows: counts.invalid_rows ?? rows.filter(
      (row) => row.errors.length > 0,
    ).length,
  };
}

describe("buildCommitRows", () => {
  it("includes clean, non-duplicate rows with their preview category", () => {
    const rows = [
      previewRow({ line: 2 }),
      previewRow({ line: 3, category: "Groceries", category_source: "rule" }),
    ];
    expect(buildCommitRows(preview(rows), {})).toEqual([
      {
        line: 2,
        date: "2025-01-15",
        description: "Coffee shop",
        amount: "-4.50",
        category: "Coffee",
      },
      {
        line: 3,
        date: "2025-01-15",
        description: "Coffee shop",
        amount: "-4.50",
        category: "Groceries",
      },
    ]);
  });

  it("filters out rows with errors and duplicate rows", () => {
    const rows = [
      previewRow({ line: 1 }),
      previewRow({ line: 2, errors: ["Missing date"] }),
      previewRow({ line: 3, duplicate: true }),
    ];
    const committed = buildCommitRows(preview(rows), {});
    expect(committed).toHaveLength(1);
    expect(committed[0]?.line).toBe(1);
  });

  it("applies per-line category overrides", () => {
    const rows = [previewRow({ line: 7 })];
    const committed = buildCommitRows(preview(rows), { 7: "Dining out" });
    expect(committed).toEqual([
      {
        line: 7,
        date: "2025-01-15",
        description: "Coffee shop",
        amount: "-4.50",
        category: "Dining out",
      },
    ]);
  });

  it("includes fallback rows with their suggested category", () => {
    const rows = [
      previewRow({
        line: 4,
        category: "Uncategorized",
        category_source: "fallback",
      }),
    ];
    const committed = buildCommitRows(preview(rows), {});
    expect(committed).toHaveLength(1);
    expect(committed[0]?.category).toBe("Uncategorized");
  });

  it("skips rows whose resolved category is empty", () => {
    const rows = [previewRow({ line: 5, category: null })];
    expect(buildCommitRows(preview(rows), {})).toEqual([]);
  });

  it("lets an override restore a category for a null-category row", () => {
    const rows = [previewRow({ line: 6, category: null })];
    const committed = buildCommitRows(preview(rows), { 6: "Groceries" });
    expect(committed).toHaveLength(1);
    expect(committed[0]?.category).toBe("Groceries");
  });

  it("keeps amounts as decimal strings without float conversion", () => {
    const rows = [
      previewRow({ line: 1, amount: "-45.67" }),
      previewRow({ line: 2, amount: "1200.00" }),
    ];
    const committed = buildCommitRows(preview(rows), {});
    expect(committed.map((row) => row.amount)).toEqual(["-45.67", "1200.00"]);
  });
});

describe("fallbackRows / invalidRows partition", () => {
  it("selects only clean non-duplicate rows whose source is fallback", () => {
    const rows = [
      previewRow({ line: 1 }),
      previewRow({
        line: 2,
        category: "Uncategorized",
        category_source: "fallback",
      }),
      previewRow({
        line: 3,
        category: "Uncategorized",
        category_source: "fallback",
        duplicate: true,
      }),
    ];
    const rowsWithFallback = fallbackRows(preview(rows));
    expect(rowsWithFallback).toHaveLength(1);
    expect(rowsWithFallback[0]?.line).toBe(2);
  });

  it("selects only rows with at least one error", () => {
    const rows = [
      previewRow({ line: 1 }),
      previewRow({ line: 2, errors: ["Missing date", "Bad amount"] }),
    ];
    const bad = invalidRows(preview(rows));
    expect(bad).toHaveLength(1);
    expect(bad[0]?.line).toBe(2);
  });

  it("partitions rows without overlap: bank vs fallback vs invalid", () => {
    const rows = [
      previewRow({ line: 1 }),
      previewRow({ line: 2, category_source: "fallback" }),
      previewRow({ line: 3, errors: ["Missing date"] }),
      previewRow({ line: 4, category_source: "fallback", errors: ["Bad amount"] }),
    ];
    const source = preview(rows);
    const banks = fallbackRows(source).concat(invalidRows(source));
    expect(banks.map((row) => row.line).sort()).toEqual([2, 3, 4]);
    expect(invalidRows(source).map((row) => row.line)).toEqual([3, 4]);
  });
});

describe("importSummary", () => {
  it("reports ready, duplicate, invalid and fallback counts", () => {
    const rows = [
      previewRow({ line: 1 }),
      previewRow({ line: 2, category_source: "fallback" }),
      previewRow({ line: 3, duplicate: true }),
      previewRow({ line: 4, errors: ["Missing date"] }),
    ];
    const source = preview(rows, {
      total_rows: 4,
      valid_rows: 2,
      duplicate_rows: 1,
      invalid_rows: 1,
    });
    expect(importSummary(source)).toEqual({
      ready: 2,
      duplicates: 1,
      invalid: 1,
      fallback: 1,
    });
  });

  it("returns zeros for an empty preview", () => {
    const source = preview([], {
      total_rows: 0,
      valid_rows: 0,
      duplicate_rows: 0,
      invalid_rows: 0,
    });
    expect(importSummary(source)).toEqual({
      ready: 0,
      duplicates: 0,
      invalid: 0,
      fallback: 0,
    });
  });
});
// ---------------------------------------------------------------------------
// Import batch history helpers (§11.3)
// ---------------------------------------------------------------------------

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
    ...overrides,
  };
}

describe("batchDisplayName", () => {
  it("uses the filename when present", () => {
    expect(batchDisplayName(batch({ filename: "feb.csv" }))).toBe("feb.csv");
  });

  it("falls back for a blank filename", () => {
    expect(batchDisplayName(batch({ filename: "   " }))).toBe("(unnamed import)");
  });
});

describe("batchSourceLabel", () => {
  it("labels csv and statement batches", () => {
    expect(batchSourceLabel(batch({ source_kind: "csv" }))).toBe("CSV");
    expect(batchSourceLabel(batch({ source_kind: "statement" }))).toBe(
      "Statement",
    );
  });
});

describe("revertConfirmMessage", () => {
  it("pluralizes transactions correctly", () => {
    expect(revertConfirmMessage(batch({ transaction_count: 1 }))).toContain(
      'Delete 1 transaction from "jan.csv"',
    );
    expect(revertConfirmMessage(batch({ transaction_count: 3 }))).toContain(
      'Delete 3 transactions from "jan.csv"',
    );
  });

  it("mentions re-importing the file", () => {
    expect(revertConfirmMessage(batch())).toContain("re-imported");
  });
});

describe("revertToastMessage", () => {
  it("reports the deleted count with the batch name", () => {
    expect(revertToastMessage(batch({ filename: "mar.csv" }), 1)).toBe(
      "Reverted mar.csv — deleted 1 transaction.",
    );
    expect(revertToastMessage(batch({ filename: "mar.csv" }), 4)).toBe(
      "Reverted mar.csv — deleted 4 transactions.",
    );
  });
});
