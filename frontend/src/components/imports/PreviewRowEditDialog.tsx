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
import { accountDisplayName } from "@/lib/accounts";
import { isPairedLeg, BUCKET_OPTIONS } from "@/lib/imports";
import type { Account, IncomeSource } from "@/types";

/** The "keep this row's own" sentinel for the dialog's selects. */
const KEEP_VALUE = "__keep__";

/** What the dialog applies to the one preview row it edits. ``null`` = keep
 *  the row's own/derived value (the choice routes only for the non-null
 *  fields, so "keep" never overwrites an existing override). */
export interface PreviewRowEditChoice {
  /** The category the row takes (null = keep its suggested/override). */
  category: string | null;
  /** The income source the row takes (null = keep its own). */
  sourceId: number | null;
  /** The account the row re-links to (null = keep the statement binding). */
  accountId: number | null;
  /** The transfer leg the row takes (null = keep its own/derived). */
  leg: "outflow" | "inflow" | "transfer" | null;
  /** §12.7zzz16: the bucket the row takes ("none" = untagged, overriding
   *  the derivation; null = keep its own/derived bucket). */
  bucket: "deposit" | "payment" | "loan" | "none" | null;
}

/**
 * §12.7zw-next: the row-end "Edit" button's full-context dialog — the
 * prominent affordance the user asked for ("a big red button that says edit
 * at the end of the row"), beside the per-cell double-click in-place
 * editors. It pre-fills the row's OWN effective values (override > derived)
 * and routes every non-"keep" choice through the parent's per-row override
 * handlers, so the preview re-renders with the new values.
 *
 * Shared by the document (bank statement) and CSV preview grids — the rows
 * differ (``BankRow`` vs ``ImportPreviewRow``) but the edit surface
 * (Category / Source / Account / Leg) and the pre-fill contract do not.
 */
export function PreviewRowEditDialog({
  title,
  subtitle,
  initial,
  categories,
  accounts,
  sources,
  onApply,
  onCancel,
}: {
  /** The dialog's heading (e.g. "Edit row — COFFEE SHOP"). */
  title: string;
  /** The row's identifying line (date · description · amount). */
  subtitle: string;
  /** The row's OWN effective values — the dialog's pre-selections. */
  initial: PreviewRowEditChoice;
  /** The category names for the Category Select. */
  categories: string[];
  /** The accounts for the re-link Select. */
  accounts: Account[];
  /** The income sources for the Source Select. */
  sources: IncomeSource[];
  /** Apply the choice to this row. */
  onApply: (choice: PreviewRowEditChoice) => void;
  /** Close without applying. */
  onCancel: () => void;
}) {
  const [category, setCategory] = useState<string>(
    initial.category ?? KEEP_VALUE,
  );
  const [sourceId, setSourceId] = useState<number | "keep">(
    initial.sourceId ?? "keep",
  );
  const [accountId, setAccountId] = useState<number | "keep">(
    initial.accountId ?? "keep",
  );
  const [leg, setLeg] = useState<"outflow" | "inflow" | "transfer" | "keep">(
    initial.leg ?? "keep",
  );
  // §12.7zzz16: the bucket pre-fills the row's OWN effective bucket —
  // "none" = untagged (the derivation stays out; the commit stamps null).
  const [bucket, setBucket] = useState<"deposit" | "payment" | "loan" | "none">(
    initial.bucket ?? "none",
  );

  const sortedSources = [...sources].sort((left, right) =>
    left.name.localeCompare(right.name),
  );

  // The Leg select's "keep this row's own" option reads as the row's own
  // PAIRED/UNPAIRED state (the grid's display rule): the pre-fill carries
  // the row's own effective leg, and "keep" never overwrites it — so the
  // option is labeled with the state the user is keeping.
  const keepLegLabel = isPairedLeg(initial.leg) ? "Paired" : "Unpaired";

  function submit() {
    onApply({
      category: category === KEEP_VALUE ? null : category,
      sourceId: sourceId === "keep" ? null : sourceId,
      accountId: accountId === "keep" ? null : accountId,
      leg: leg === "keep" ? null : leg,
      // §12.7zzz16: the bucket pre-fills the row's own tag ("none" =
      // untagged) — the choice routes as-is (never "keep": the bucket
      // select always carries an explicit value).
      bucket,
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
        aria-labelledby="preview-row-edit-title"
      >
        <div className="space-y-1">
          <h2 id="preview-row-edit-title" className="text-lg font-semibold">
            {title}
          </h2>
          <p className="truncate text-xs text-muted-foreground">{subtitle}</p>
          <p className="text-xs text-muted-foreground">
            The dialog pre-fills this row's own values. Only the fields you
            change are applied.
          </p>
        </div>

        <Field label="Category" htmlFor="preview-row-edit-category">
          <Select value={category} onValueChange={setCategory}>
            <SelectTrigger
              id="preview-row-edit-category"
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

        <Field label="Account" htmlFor="preview-row-edit-account">
          <Select
            value={String(accountId)}
            onValueChange={(value) =>
              setAccountId(value === KEEP_VALUE ? "keep" : Number(value))
            }
          >
            <SelectTrigger
              id="preview-row-edit-account"
              aria-label="Account for this row"
            >
              <SelectValue placeholder="Keep this row's own" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={KEEP_VALUE}>Keep this row's own</SelectItem>
              {accounts.map((account) => (
                <SelectItem key={account.id} value={String(account.id)}>
                  {accountDisplayName(account)}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </Field>

        <Field label="Source" htmlFor="preview-row-edit-source">
          <Select
            value={String(sourceId)}
            onValueChange={(value) =>
              setSourceId(value === KEEP_VALUE ? "keep" : Number(value))
            }
          >
            <SelectTrigger
              id="preview-row-edit-source"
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

        <Field label="Leg" htmlFor="preview-row-edit-leg">
          <Select
            value={leg}
            onValueChange={(value) =>
              setLeg(
                value === KEEP_VALUE
                  ? "keep"
                  : (value as "outflow" | "inflow" | "transfer"),
              )
            }
          >
            <SelectTrigger id="preview-row-edit-leg" aria-label="Leg for this row">
              <SelectValue placeholder={keepLegLabel} />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={KEEP_VALUE}>{keepLegLabel}</SelectItem>
              <SelectItem value="outflow">Outflow</SelectItem>
              <SelectItem value="inflow">Inflow</SelectItem>
              <SelectItem value="transfer">Transfer</SelectItem>
            </SelectContent>
          </Select>
        </Field>

        {/* §12.7zzz16: the bucket override — the derive stage tags it from
            the account kind + the row's sign; the explicit choice (including
            "— none —") WINS over that derivation. */}
        <Field
          label="Bucket"
          htmlFor="preview-row-edit-bucket"
          hint="Which world this row belongs to — the plan derives it; override here to win."
        >
          <Select
            value={bucket}
            onValueChange={(value) =>
              setBucket(value as "deposit" | "payment" | "loan" | "none")
            }
          >
            <SelectTrigger
              id="preview-row-edit-bucket"
              aria-label="Bucket for this row"
            >
              <SelectValue placeholder="Bucket" />
            </SelectTrigger>
            <SelectContent>
              {BUCKET_OPTIONS.map((option) => (
                <SelectItem key={option.value} value={option.value}>
                  {option.label}
                </SelectItem>
              ))}
              <SelectItem value="none">— none — (untagged)</SelectItem>
            </SelectContent>
          </Select>
        </Field>

        <div className="flex justify-end gap-2">
          <Button type="button" variant="ghost" onClick={onCancel}>
            Cancel
          </Button>
          <Button type="button" onClick={submit}>
            Apply
          </Button>
        </div>
      </div>
    </div>
  );
}