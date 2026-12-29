import { useEffect, useState } from "react";

import { Field } from "@/components/forms/Field";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { categorySourceLabel, BUCKET_OPTIONS } from "@/lib/imports";
import type { Account, IncomeSource, ProcessedRow } from "@/types";

/** The "no change" sentinel for the dialog's selects. */
const KEEP_VALUE = "__keep__";

/** What the dialog applies to every selected row. */
export interface ProcessedEditChoice {
  /** The category the rows take (null = keep each row's own). */
  category: string | null;
  /** The account the rows re-link to (null = keep each row's own). */
  accountId: number | null;
  /** The income source the rows take (null = keep each row's own). */
  sourceId: number | null;
  /** §12.7zr: the transfer leg the rows take (null = keep each row's own
   *  — the plan's auto-pair derivation applies). */
  leg: "outflow" | "inflow" | "transfer" | null;
  /** §12.7zzz16: the bucket the rows take ("none" = untagged, overriding
   *  the derivation; null = keep each row's own derived bucket). */
  bucket: "deposit" | "payment" | "loan" | "none" | null;
}

/** The most common non-null value among the selected rows — the dialog's
 *  initial selection (so an edit pre-fills with what the rows already
 *  share instead of a blank). */
function commonValue<T>(rows: ProcessedRow[], pick: (row: ProcessedRow) => T | null): T | null {
  const counts = new Map<T, number>();
  for (const row of rows) {
    const value = pick(row);
    if (value === null) continue;
    counts.set(value, (counts.get(value) ?? 0) + 1);
  }
  let best: T | null = null;
  let bestCount = 0;
  for (const [value, count] of counts) {
    if (count > bestCount) {
      best = value;
      bestCount = count;
    }
  }
  return best;
}

/** §12.7zv: one possible-change block — the field's derived value across the
 *  selected rows, its provenance and the current select value, so the user
 *  reviews what the plan derived BEFORE deciding to accept or keep. */
function PossibleChange({
  label,
  value,
  provenance,
  hint,
}: {
  label: string;
  value: string;
  provenance: string | null;
  hint: string;
}) {
  return (
    <div className="space-y-0.5 rounded-md border bg-muted/30 p-2">
      <div className="flex items-center gap-2">
        <span className="text-xs font-medium text-muted-foreground">
          {label}
        </span>
        <span className="text-xs font-medium text-foreground">{value}</span>
        {provenance !== null && (
          <Badge variant="outline" className="text-[10px]">
            {provenance}
          </Badge>
        )}
      </div>
      <p className="text-[11px] text-muted-foreground">{hint}</p>
    </div>
  );
}

/**
 * §12.7zp: the "Edit Selected" dialog — one form applied to every selected
 * row of the processed grid (Category / Account / Source / Bucket).
 *
 * §12.7zzz16: the Bucket select WINS the derive stage's sign/kind
 * derivation — the dialog still shows what the selected rows will derive
 * (the possible-changes review block), but the explicit choice (including
 * "— none —") overrides it.
 *
 * Applying the choice re-previews the plan server-side (the parent re-runs
 * the process POST) and the grid refreshes.
 *
 * The dialog never commits on its own — "Apply" hands the choice back to
 * the parent (per-row overrides), which re-sends the rows to processing.
 */
export function ProcessedEditDialog({
  rows,
  accounts,
  categories,
  sources,
  onApply,
  onCancel,
}: {
  /** The selected rows (the dialog pre-fills from their common values). */
  rows: ProcessedRow[];
  /** The accounts for the re-link Select. */
  accounts: Account[];
  /** The category names for the Category Select. */
  categories: string[];
  /** The income sources for the Source Select. */
  sources: IncomeSource[];
  /** Apply the choice to every selected row. */
  onApply: (choice: ProcessedEditChoice) => void;
  /** Close without applying. */
  onCancel: () => void;
}) {
  const initialCategory = commonValue(rows, (row) => row.category);
  const initialAccountId = commonValue(rows, (row) => row.account_id);
  const initialSourceId = commonValue(rows, (row) => row.source_id);
  const initialLeg = commonValue(rows, (row) => row.leg);
  // §12.7zzz16: the selection's common derived bucket — the select's
  // initial value (the derivation review still shows it).
  const initialBucket = commonValue(rows, (row) => row.bucket);
  const [category, setCategory] = useState<string>(
    initialCategory ?? KEEP_VALUE,
  );
  const [accountId, setAccountId] = useState<number | "keep">(
    initialAccountId ?? "keep",
  );
  const [sourceId, setSourceId] = useState<number | "keep">(
    initialSourceId ?? "keep",
  );
  const [leg, setLeg] = useState<"outflow" | "inflow" | "transfer" | "keep">(
    initialLeg ?? "keep",
  );
  // §12.7zzz16: the bucket starts as the selection's common derived value
  // ("keep" = the derivation applies; "none" = the explicit untagged).
  const [bucket, setBucket] = useState<"deposit" | "payment" | "loan" | "keep" | "none">(
    initialBucket ?? "keep",
  );
  const [busy, setBusy] = useState(false);

  // Pre-fill on every open (the selection changes while the dialog is
  // closed; a stale form would apply the wrong common value).
  useEffect(() => {
    setCategory(initialCategory ?? KEEP_VALUE);
    setAccountId(initialAccountId ?? "keep");
    setSourceId(initialSourceId ?? "keep");
    setLeg(initialLeg ?? "keep");
    setBucket(initialBucket ?? "keep");
    setBusy(false);
    // The rows' common values are the form's seed; re-run when the rows
    // identity changes (the parent re-renders the dialog per selection).
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rows]);

  // The bucket the selected rows will derive — the most common bucket
  // among them (the derivation is per-row; the dialog states it plainly).
  const derivedBucket = commonValue(rows, (row) => row.bucket);

  // §12.7zv: the possible-changes review — what the plan DERIVED per field
  // across the selected rows (the common value + its provenance), so the
  // user reviews the derivation before deciding to accept it or keep each
  // row's own. Derived categories carry their suggestion-source badge; a
  // derived source shows its name; the derived leg shows its direction.
  const derivedCategory = commonValue(rows, (row) => row.category);
  const derivedCategorySource = commonValue(
    rows,
    (row) => row.category_source,
  );
  const derivedSourceName = commonValue(rows, (row) => row.source_name ?? null);
  const derivedAccountLabel = commonValue(
    rows,
    (row) => row.account?.label ?? null,
  );
  const derivedLeg = commonValue(rows, (row) => row.leg);
  const suggestedCategory =
    derivedCategorySource === "new" || derivedCategorySource === "fallback";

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
      // §12.7zzz16: the explicit "none" clears the tag; any other choice
      // overrides the derivation.
      bucket: bucket === "keep" ? null : bucket,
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
        aria-labelledby="process-edit-title"
      >
        <div className="space-y-1">
          <h2 id="process-edit-title" className="text-lg font-semibold">
            Edit {rows.length} selected row{rows.length === 1 ? "" : "s"}
          </h2>
          <p className="text-xs text-muted-foreground">
            The choice applies to every selected row; rows you do not touch
            keep their own values. Applying re-previews the plan.
          </p>
        </div>

        {/* §12.7zv: the possible-changes review — the plan's per-field
            derivations across the selected rows (the derived value + its
            provenance), so the user sees WHAT the plan derived before
            accepting it or keeping each row's own. */}
        <div className="space-y-2 rounded-lg border bg-muted/20 p-3">
          <p className="text-xs font-medium text-muted-foreground">
            Possible changes the plan derived
          </p>
          {derivedCategory !== null && (
            <PossibleChange
              label="Category"
              value={derivedCategory}
              provenance={
                derivedCategorySource !== null
                  ? categorySourceLabel(derivedCategorySource)
                  : null
              }
              hint={
                suggestedCategory
                  ? "A suggestion (not yet resolved) — accept it or pick a confirmed category."
                  : "Resolved by the rule chain — accept it or keep each row's own."
              }
            />
          )}
          {derivedSourceName !== null && (
            <PossibleChange
              label="Source"
              value={derivedSourceName}
              provenance={null}
              hint="Derived from the description's family label — accept it or keep each row's own."
            />
          )}
          {derivedAccountLabel !== null && (
            <PossibleChange
              label="Account"
              value={derivedAccountLabel}
              provenance={null}
              hint="The resolved binding — accept it or re-link the rows."
            />
          )}
          {derivedLeg !== null && (
            <PossibleChange
              label="Leg"
              value={
                derivedLeg === "outflow"
                  ? "Outflow"
                  : derivedLeg === "inflow"
                    ? "Inflow"
                    : "Transfer (unpaired)"
              }
              provenance={null}
              hint="The plan's transfer-pair stamp — accept it or set the direction."
            />
          )}
          <PossibleChange
            label="Bucket"
            value={derivedBucket === null ? "untagged" : derivedBucket}
            provenance={null}
            hint="Derived from the account kind + the row's sign — the Bucket select overrides it."
          />
        </div>

        <Field label="Category" htmlFor="process-edit-category">
          <Select
            value={category}
            onValueChange={setCategory}
            disabled={busy}
          >
            <SelectTrigger
              id="process-edit-category"
              aria-label="Category to apply"
            >
              <SelectValue placeholder="Keep each row's own" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={KEEP_VALUE}>Keep each row's own</SelectItem>
              {categories.map((name) => (
                <SelectItem key={name} value={name}>
                  {name}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </Field>

        <Field label="Account" htmlFor="process-edit-account">
          <Select
            value={String(accountId)}
            onValueChange={(value) =>
              setAccountId(value === KEEP_VALUE ? "keep" : Number(value))
            }
            disabled={busy}
          >
            <SelectTrigger
              id="process-edit-account"
              aria-label="Account to apply"
            >
              <SelectValue placeholder="Keep each row's own" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={KEEP_VALUE}>Keep each row's own</SelectItem>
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

        <Field label="Source" htmlFor="process-edit-source">
          <Select
            value={String(sourceId)}
            onValueChange={(value) =>
              setSourceId(value === KEEP_VALUE ? "keep" : Number(value))
            }
            disabled={busy}
          >
            <SelectTrigger id="process-edit-source" aria-label="Source to apply">
              <SelectValue placeholder="Keep each row's own" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={KEEP_VALUE}>Keep each row's own</SelectItem>
              {sortedSources.map((source) => (
                <SelectItem key={source.id} value={String(source.id)}>
                  {source.name}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </Field>

        {/* §12.7zr: the transfer-leg override — the plan's auto-pair
            derivation normally stamps this row; the explicit choice wins
            (the pairing math still runs, the Transfer row still forms). */}
        <Field label="Leg" htmlFor="process-edit-leg">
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
            <SelectTrigger id="process-edit-leg" aria-label="Leg to apply">
              <SelectValue placeholder="Keep each row's own" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={KEEP_VALUE}>Keep each row's own</SelectItem>
              <SelectItem value="outflow">Outflow</SelectItem>
              <SelectItem value="inflow">Inflow</SelectItem>
              <SelectItem value="transfer">Transfer (unpaired)</SelectItem>
            </SelectContent>
          </Select>
        </Field>

        {/* §12.7zzz16: the bucket override — the plan derives it from the
            account kind + the row's sign; the explicit choice (including
            "— none —") WINS over that derivation. */}
        <Field
          label="Bucket"
          htmlFor="process-edit-bucket"
          hint="Which world the rows belong to — the plan derives it; override here to win."
        >
          <Select
            value={bucket}
            onValueChange={(value) =>
              setBucket(
                value === KEEP_VALUE
                  ? "keep"
                  : (value as "deposit" | "payment" | "loan" | "none"),
              )
            }
            disabled={busy}
          >
            <SelectTrigger id="process-edit-bucket" aria-label="Bucket to apply">
              <SelectValue placeholder="Keep each row's own" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={KEEP_VALUE}>Keep each row's own</SelectItem>
              {BUCKET_OPTIONS.map((option) => (
                <SelectItem key={option.value} value={option.value}>
                  {option.label}
                </SelectItem>
              ))}
              <SelectItem value="none">— none — (untagged)</SelectItem>
            </SelectContent>
          </Select>
        </Field>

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