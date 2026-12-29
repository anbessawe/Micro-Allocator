import { describe, expect, it } from "vitest";

import type {
  Category,
  ImportBatch,
  ImportPreview,
  ImportPreviewRow,
} from "@/types";
import {
  batchDisplayName,
  batchSourceLabel,
  buildCommitRows,
  buildProcessRows,
  categorySourceBadgeVariant,
  categorySourceLabel,
  categoryNameExists,
  categoryNameKey,
  fallbackRows,
  importSummary,
  invalidRows,
  isPairedLeg,
  newCategoryGroups,
  newCategoryRows,
  purgeToastMessage,
  revertConfirmMessage,
  revertToastMessage,
  rowStatus,
  rowStatusLabel,
  rowStatusBadgeVariant,
  signCompatibleNames,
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

function preview(
  rows: ImportPreviewRow[],
  counts: {
    total_rows?: number;
    valid_rows?: number;
    duplicate_rows?: number;
    invalid_rows?: number;
    new_category_rows?: number;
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
    new_category_rows:
      counts.new_category_rows ??
      rows.filter(
        (row) =>
          row.errors.length === 0 &&
          !row.duplicate &&
          row.category_source === "new",
      ).length,
    account_match: null,
  };
}

describe("buildCommitRows", () => {
  it("carries the review-selected source_id when a source override exists (§12.7zo)", () => {
    const rows = [previewRow({ line: 9 })];
    const committed = buildCommitRows(preview(rows), {}, { 9: 7 });
    expect(committed).toEqual([
      {
        line: 9,
        date: "2025-01-15",
        description: "Coffee shop",
        amount: "-4.50",
        category: "Coffee",
        source_id: 7,
      },
    ]);
  });

  it("omits source_id for rows without a source override (§12.7zo)", () => {
    const rows = [previewRow({ line: 9 })];
    const committed = buildCommitRows(preview(rows), {}, { 10: 7 });
    expect(committed[0]).not.toHaveProperty("source_id");
  });

  it("carries a per-line transfer-leg override on the commit rows (§12.7zr)", () => {
    const rows = [previewRow({ line: 9 })];
    const committed = buildCommitRows(preview(rows), {}, {}, { 9: "inflow" });
    expect(committed[0]?.leg).toBe("inflow");
    // Without an override the field is omitted (the plan derives it).
    const plain = buildCommitRows(preview(rows), {});
    expect(plain[0]).not.toHaveProperty("leg");
  });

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

  it("carries the bucket override onto the commit row only when set (§12.7zzz16)", () => {
    const rows = [previewRow({ line: 7 }), previewRow({ line: 8 })];
    const committed = buildCommitRows(preview(rows), {}, {}, {}, { 7: "loan" });
    expect(committed).toHaveLength(2);
    // The override rides row 7; row 8 keeps NO bucket key (the commit
    // derives its bucket as before).
    expect(committed[0]?.bucket).toBe("loan");
    expect(committed[1]?.bucket).toBeUndefined();
  });
});

describe("buildProcessRows (§12.7zp)", () => {
  it("carries the category source, source_id and account_id re-links", () => {
    const rows = [previewRow({ line: 9, category_source: "rule" })];
    const processed = buildProcessRows(preview(rows), {}, { 9: 7 }, { 9: 3 });
    expect(processed).toEqual([
      {
        line: 9,
        date: "2025-01-15",
        description: "Coffee shop",
        amount: "-4.50",
        category: "Coffee",
        category_source: "rule",
        source_id: 7,
        account_id: 3,
        leg: null,
        bucket: null,
      },
    ]);
  });

  it("defaults source_id and account_id to null", () => {
    const rows = [previewRow({ line: 2 })];
    const processed = buildProcessRows(preview(rows), {});
    expect(processed[0]?.source_id).toBeNull();
    expect(processed[0]?.account_id).toBeNull();
    expect(processed[0]?.leg).toBeNull();
    expect(processed[0]?.category_source).toBe("bank");
  });

  it("carries a per-line transfer-leg override (§12.7zr)", () => {
    const rows = [previewRow({ line: 9 })];
    const processed = buildProcessRows(
      preview(rows),
      {},
      {},
      {},
      { 9: "inflow" },
    );
    expect(processed[0]?.leg).toBe("inflow");
    // A null override keeps the plan's derivation.
    const cleared = buildProcessRows(preview(rows), {}, {}, {}, { 9: null });
    expect(cleared[0]?.leg).toBeNull();
  });

  it("filters out error/duplicate rows like buildCommitRows", () => {
    const rows = [
      previewRow({ line: 1 }),
      previewRow({ line: 2, errors: ["Missing date"] }),
      previewRow({ line: 3, duplicate: true }),
    ];
    const processed = buildProcessRows(preview(rows), {});
    expect(processed).toHaveLength(1);
    expect(processed[0]?.line).toBe(1);
  });

  it("applies per-line category overrides and skips unresolved new rows", () => {
    const rows = [
      previewRow({ line: 7, category: null, category_source: "new" }),
      previewRow({ line: 8, category: "Coffee" }),
    ];
    expect(buildProcessRows(preview(rows), {})).toHaveLength(1);
    expect(buildProcessRows(preview(rows), {})[0]?.line).toBe(8);
    const overridden = buildProcessRows(preview(rows), { 7: "Groceries" });
    expect(overridden).toHaveLength(2);
    expect(overridden[0]?.category).toBe("Groceries");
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
      newCategories: 0,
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
      newCategories: 0,
    });
  });
});

// ---------------------------------------------------------------------------
// Bank-category mapping helpers (§12.1)
// ---------------------------------------------------------------------------

const SEED_CATEGORIES: Category[] = [
  {
    id: 1,
    name: "Food & Dining",
    description: "Groceries, restaurants",
    is_income: false,
    parent_category: null,
    usage_count: 0,
  },
  {
    id: 2,
    name: "Other Income",
    description: "Other sources of income",
    is_income: true,
    parent_category: null,
    usage_count: 0,
  },
];

describe("signCompatibleNames (§12.7c sign-agnostic)", () => {
  it("offers a sign-agnostic category (Refund) for both signs", () => {
    const refund: Category = {
      id: 5,
      name: "Refund",
      description: "Refunds, credits and reversals",
      is_income: false,
      sign_agnostic: true,
      parent_category: null,
      usage_count: 0,
    };
    const categories = [...SEED_CATEGORIES, refund];
    const payment = signCompatibleNames(categories, false);
    const income = signCompatibleNames(categories, true);
    expect(payment).toContain("Refund");
    expect(income).toContain("Refund");
    // Sign-strict categories stay filtered per sign.
    expect(payment).not.toContain("Other Income");
    expect(income).not.toContain("Food & Dining");
  });
});

describe("buildCommitRows with new categories (§12.1)", () => {
  it("skips new rows unless an override exists", () => {
    const rows = [
      previewRow({ line: 1 }),
      previewRow({
        line: 2,
        category: "Merchandise",
        category_source: "new",
        bank_category: "Merchandise",
    bucket: null,
    leg: null,
    leg_partner_line: null,
    source_id: null,
      }),
    ];
    const committed = buildCommitRows(preview(rows), {});
    expect(committed).toHaveLength(1);
    expect(committed[0]?.line).toBe(1);
  });

  it("keeps a new row once it has an override", () => {
    const rows = [
      previewRow({
        line: 3,
        category: "Merchandise",
        category_source: "new",
        bank_category: "Merchandise",
    bucket: null,
    leg: null,
    leg_partner_line: null,
    source_id: null,
      }),
    ];
    const committed = buildCommitRows(preview(rows), { 3: "Food & Dining" });
    expect(committed).toHaveLength(1);
    expect(committed[0]?.category).toBe("Food & Dining");
  });
});

describe("newCategoryRows / newCategoryGroups", () => {
  it("selects only clean non-duplicate new rows with a proposed name", () => {
    const rows = [
      previewRow({ line: 1 }),
      previewRow({
        line: 2,
        category: "Merchandise",
        category_source: "new",
        bank_category: "Merchandise",
    bucket: null,
    leg: null,
    leg_partner_line: null,
    source_id: null,
      }),
      previewRow({
        line: 3,
        category: "Merchandise",
        category_source: "new",
        duplicate: true,
      }),
      previewRow({
        line: 4,
        category: "Merchandise",
        category_source: "new",
        errors: ["Bad amount"],
      }),
    ];
    const source = preview(rows);
    const clean = newCategoryRows(source);
    expect(clean).toHaveLength(1);
    expect(clean[0]?.line).toBe(2);
    expect(newCategoryGroups(source)).toHaveLength(1);
  });

  it("groups rows by proposed name and sign, income groups first", () => {
    const rows = [
      previewRow({
        line: 1,
        category: "Merchandise",
        amount: "-105.82",
        category_source: "new",
        bank_category: "Merchandise",
    bucket: null,
    leg: null,
    leg_partner_line: null,
    source_id: null,
      }),
      previewRow({
        line: 2,
        category: "Merchandise",
        amount: "-9.99",
        category_source: "new",
        bank_category: "Merchandise",
    bucket: null,
    leg: null,
    leg_partner_line: null,
    source_id: null,
      }),
      previewRow({
        line: 3,
        category: "Merchandise",
        amount: "3500.00",
        category_source: "new",
        bank_category: "Merchandise",
    bucket: null,
    leg: null,
    leg_partner_line: null,
    source_id: null,
      }),
      previewRow({
        line: 4,
        category: "Airfare",
        amount: "-412.10",
        category_source: "new",
        bank_category: "Airfare",
      }),
      previewRow({
        line: 5,
        category: "Airfare",
        amount: "20.00",
        category_source: "new",
        bank_category: "Airfare",
      }),
    ];
    const groups = newCategoryGroups(preview(rows));
    // Names sort alphabetically; within a name the income group comes first.
    expect(groups.map((group) => [group.name, group.isIncome])).toEqual([
      ["Airfare", true],
      ["Airfare", false],
      ["Merchandise", true],
      ["Merchandise", false],
    ]);
    expect(groups[0]?.rows.map((item) => item.line)).toEqual([5]);
    expect(groups[1]?.rows.map((item) => item.line)).toEqual([4]);
    expect(groups[2]?.rows.map((item) => item.line)).toEqual([3]);
    expect(groups[3]?.rows.map((item) => item.line)).toEqual([1, 2]);
    expect(groups[3]?.bankCategory).toBe("Merchandise");
  });
});

describe("rowStatus matrix", () => {
  it("classifies invalid, duplicate, needs-category and ready rows", () => {
    expect(rowStatus(previewRow({ errors: ["Bad amount"] }))).toBe("invalid");
    expect(rowStatus(previewRow({ duplicate: true }))).toBe("duplicate");
    expect(
      rowStatus(previewRow({ category: "Merchandise", category_source: "new" })),
    ).toBe("needs_category");
    expect(rowStatus(previewRow())).toBe("ready");
  });

  it("maps each status to its badge variant and label", () => {
    expect(rowStatusBadgeVariant("invalid")).toBe("destructive");
    expect(rowStatusBadgeVariant("duplicate")).toBe("secondary");
    expect(rowStatusBadgeVariant("needs_category")).toBe("warning");
    expect(rowStatusBadgeVariant("ready")).toBe("outline");
    expect(rowStatusLabel("needs_category")).toBe("Needs category");
    expect(rowStatusLabel("ready")).toBe("ready");
  });
});

describe("category source labels and variants", () => {
  it("labels every source", () => {
    expect(categorySourceLabel("bank")).toBe("Bank");
    expect(categorySourceLabel("mapped")).toBe("Mapped");
    expect(categorySourceLabel("new")).toBe("New");
    expect(categorySourceLabel("rule")).toBe("Rule");
    expect(categorySourceLabel("fallback")).toBe("Fallback");
  });

  it("variants flag New and Fallback for review", () => {
    expect(categorySourceBadgeVariant("bank")).toBe("secondary");
    expect(categorySourceBadgeVariant("mapped")).toBe("secondary");
    expect(categorySourceBadgeVariant("new")).toBe("warning");
    expect(categorySourceBadgeVariant("rule")).toBe("outline");
    expect(categorySourceBadgeVariant("fallback")).toBe("warning");
  });
});

describe("isPairedLeg (the Leg column's display rule)", () => {
  it("a completed transfer half (outflow/inflow) is paired", () => {
    expect(isPairedLeg("outflow")).toBe(true);
    expect(isPairedLeg("inflow")).toBe(true);
  });

  it("a null leg and the neutral transfer stamp are unpaired", () => {
    expect(isPairedLeg("transfer")).toBe(false);
    expect(isPairedLeg(null)).toBe(false);
  });
});

describe("category name duplicate equality", () => {
  it("trims, collapses whitespace and lowercases before comparing", () => {
    expect(categoryNameKey("  Food   &  DINING ")).toBe("food & dining");
    expect(categoryNameExists(SEED_CATEGORIES, "food & dining")).toBe(true);
    expect(categoryNameExists(SEED_CATEGORIES, "  Merchandise ")).toBe(false);
  });
});

describe("importSummary with new categories", () => {
  it("counts clean new rows in newCategories", () => {
    const rows = [
      previewRow({ line: 1 }),
      previewRow({
        line: 2,
        category: "Merchandise",
        category_source: "new",
        bank_category: "Merchandise",
    bucket: null,
    leg: null,
    leg_partner_line: null,
    source_id: null,
      }),
      previewRow({
        line: 3,
        category: "Merchandise",
        category_source: "new",
        bank_category: "Merchandise",
    bucket: null,
    leg: null,
    leg_partner_line: null,
    source_id: null,
        duplicate: true,
      }),
    ];
    const summary = importSummary(preview(rows));
    expect(summary.newCategories).toBe(1);
    expect(summary.fallback).toBe(0);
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
    unbound_count: 0,
    document_import_id: null,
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

describe("purgeToastMessage", () => {
  it("pluralizes the purged batch count", () => {
    expect(purgeToastMessage(1)).toBe("Removed 1 reverted batch from history.");
    expect(purgeToastMessage(17)).toBe(
      "Removed 17 reverted batches from history.",
    );
  });
});
