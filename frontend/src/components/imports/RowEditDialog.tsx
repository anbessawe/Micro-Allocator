import { useState } from "react";

import { Field } from "@/components/forms/Field";
import { Button } from "@/components/ui/button";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import type { Account, IncomeSource, ProcessedRow } from "@/types";

/** The "no change" sentinel for the dialog's selects. */
const KEEP_VALUE = "__keep__";

/** What the dialog applies to the one row it edits. */
export interface RowEditChoice {
  /** The category the row takes (null = keep its own). */
  category: string | null;
  /** The account the row re-links to (null = keep its own). */
  accountId: number | null;
  /** The income source the row takes (null = keep its own). */
  sourceId: number | null;
  /** The transfer leg the row takes (null = keep its own — the plan's
   *  auto-pair derivation applies). */
  leg: "outflow" | "inflow" | "transfer" | null;
}

/**
 * §12.7zv: the per-row "Edit row" dialog — the FULL-CONTEXT editor for one
 * processed row (the row-end Edit action). Unlike the bulk "Edit Selected"
 * dialog (which applies one common choice to many rows), this shows the row's
 * own current values as the Selects' pre-selections and lets the user change
 * any field in one place: Category, Account (re-link), Source and the
 * transfer Leg. The bucket stays READ-ONLY — the plan derives it from the
 * account kind + the row's sign, so the dialog states what the row will
 * derive ("will derive: X") instead of offering a second control.
 *
 * The dialog never commits on its own — "Apply" hands the choice back to the
 * parent (per-row overrides), which re-sends the rows to processing so the
 * plan refreshes.
 */
export function RowEditDialog({
  row,
  accounts,
  categories,
  sources,
  onApply,
  onCancel,
}: {
  /** The row being edited (the dialog pre-fills from its own values). */
  row: ProcessedRow;
  /** The accounts for the re-link Select. */
  accounts: Account[];
  /** The category names for the Category Select. */
  categories: string[];
  /** The income sources for the Source Select. */
  sources: IncomeSource[];
  /** Apply the choice to this row. */
  onApply: (choice: RowEditChoice) => void;
  /** Close without applying. */
  onCancel: () => void;
}) {
  // Pre-fill from the row's OWN values (the full-context editor).
  const [category, setCategory] = useState<string>(
    row.category ?? KEEP_VALUE,
  );
  const [accountId, setAccountId] = useState<number | "keep">(
    row.account_id ?? "keep",
  );
  const [sourceId, setSourceId] = useState<number | "keep">(
    row.source_id ?? "keep",
  );
  const [leg, setLeg] = useState<"outflow" | "inflow" | "transfer" | "keep">(
    row.leg ?? "keep",
  );
  const [busy, setBusy] = useState(false);

  const sortedSources = [...sources].sort((left, right) =>
    left.name.localeCompare(right.name),
  );

  function submit() {
    setBusy(true);
    onApply({
      category: category === KEEP_VALUE ? null : category,
      accountId: accountId === "keep" ? null : accountId,
      sourceId: sourceId === "keep" ? null : sourceId,
      leg: leg === "keep" ? null : leg,
    });
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-foreground/40 p-4 sm:items-center"
      role="presentation"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onCancel();
      }}
    >
      <div
        className="w-full max-w-md space-y-4 rounded-lg border bg-background p-5 shadow-lg"
        role="dialog"
        aria-modal="true"
        aria-labelledby="row-edit-title"
      >
        <div className="space-y-1">
          <h2 id="row-edit-title" className="text-lg font-semibold">
            Edit row {row.line}
          </h2>
          <p className="truncate text-xs text-muted-foreground">
            {row.date} · {row.description} · {row.amount}
          </p>
          <p className="text-xs text-muted-foreground">
            The dialog pre-fills this row's own values. Apply re-previews the
            plan.
          </p>
        </div>

        <Field label="Category" htmlFor="row-edit-category">
          <Select value={category} onValueChange={setCategory} disabled={busy}>
            <SelectTrigger
              id="row-edit-category"
              aria-label="Category for this row"
            >
              <SelectValue placeholder="Keep this row's own" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={KEEP_VALUE}>Keep this row's own</SelectItem>
              {categories.map((name) => (
                <SelectItem key={name} value={name}>
                  {name}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </Field>

        <Field label="Account" htmlFor="row-edit-account">
          <Select
            value={String(accountId)}
            onValueChange={(value) =>
              setAccountId(value === KEEP_VALUE ? "keep" : Number(value))
            }
            disabled={busy}
          >
            <SelectTrigger
              id="row-edit-account"
              aria-label="Account for this row"
            >
              <SelectValue placeholder="Keep this row's own" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={KEEP_VALUE}>Keep this row's own</SelectItem>
              {accounts.map((account) => (
                <SelectItem key={account.id} value={String(account.id)}>
                  {account.label.trim() !== ""
                    ? account.label
                    : `${account.institution} ${account.account_number}`}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </Field>

        <Field label="Source" htmlFor="row-edit-source">
          <Select
            value={String(sourceId)}
            onValueChange={(value) =>
              setSourceId(value === KEEP_VALUE ? "keep" : Number(value))
            }
            disabled={busy}
          >
            <SelectTrigger
              id="row-edit-source"
              aria-label="Source for this row"
            >
              <SelectValue placeholder="Keep this row's own" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={KEEP_VALUE}>Keep this row's own</SelectItem>
              {sortedSources.map((source) => (
                <SelectItem key={source.id} value={String(source.id)}>
                  {source.name}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </Field>

        <Field label="Leg" htmlFor="row-edit-leg">
          <Select
            value={leg}
            onValueChange={(value) =>
              setLeg(
                value === KEEP_VALUE
                  ? "keep"
                  : (value as "outflow" | "inflow" | "transfer"),
              )
            }
            disabled={busy}
          >
            <SelectTrigger id="row-edit-leg" aria-label="Leg for this row">
              <SelectValue placeholder="Keep this row's own" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={KEEP_VALUE}>Keep this row's own</SelectItem>
              <SelectItem value="outflow">Outflow</SelectItem>
              <SelectItem value="inflow">Inflow</SelectItem>
              <SelectItem value="transfer">Transfer (unpaired)</SelectItem>
            </SelectContent>
          </Select>
        </Field>

        <p className="text-xs text-muted-foreground">
          Bucket:{" "}
          <span className="font-medium text-foreground">
            {row.bucket === null ? "untagged" : `will derive: ${row.bucket}`}
          </span>
          {" (derived from the account/category — read-only)."}
        </p>

        <div className="flex flex-wrap items-center justify-end gap-2">
          <Button
            type="button"
            variant="ghost"
            onClick={onCancel}
            disabled={busy}
          >
            Cancel
          </Button>
          <Button type="button" onClick={submit} disabled={busy}>
            {busy ? "Applying…" : "Apply"}
          </Button>
        </div>
      </div>
    </div>
  );
}