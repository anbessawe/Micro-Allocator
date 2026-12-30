import {
  CalendarDays,
  CircleCheck,
  Eye,
  EyeOff,
  RefreshCw,
  Trash2,
  TriangleAlert,
  Upload,
  UserPlus,
} from "lucide-react";
import { useMemo, useState } from "react";

import { EmptyState, LoadingState } from "@/components/common/States";
import { DataTable, type DataTableColumn } from "@/components/grid/DataTable";
import { ProcessedGrid } from "@/components/imports/ProcessedGrid";
import { MortgageActivityTable } from "@/components/mortgage/MortgageActivityTable";
import { MortgagePaymentHistoryTable } from "@/components/mortgage/MortgagePaymentHistoryTable";
import { formatDate, formatSignedMoney } from "@/lib/format";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import type { AccountDraft } from "@/components/forms/AccountCreateForm";
import type { AccountKind } from "@/types";
import { AccountCreateForm } from "@/components/forms/AccountCreateForm";
import {
  DOCUMENT_KINDS,
  bankRows,
  commitFieldsFor,
  describeCommit,
  editableFieldLabel,
  editableKeysFor,
  kindLabel,
  maskTin,
  mortgageActivityRows,
  mortgagePaymentRows,
} from "@/lib/documents";
import type { BankRow } from "@/lib/documents";
import { PreviewRowEditDialog, type PreviewRowEditChoice } from "@/components/imports/PreviewRowEditDialog";
import {
  accountDisplayName,
  parseAccountLabel,
  UNBOUND_VALUE,
} from "@/lib/accounts";
import { formatPercent } from "@/lib/format";
import { isPairedLeg } from "@/lib/imports";
import type { DocumentQueueItem } from "@/lib/importQueue";
import { queueStatusLabel } from "@/lib/importQueue";
import type {
  Account,
  AiCategorySuggestion,
  Category,
  DocumentCommitResult,
  DocumentKind,
  IncomeSource,
  MortgageSuggestion,
  ProcessedRow,
} from "@/types";

/**
 * "(document #7 · batch #3)" / "(batches #3, #4)" reference for the
 * committed summary. A combined multi-account bank statement commits one
 * import batch per account (and has no document row — `document_id` is
 * null), so the batches show on their own. Empty when there is neither.
 */
function commitReference(result: DocumentCommitResult): string {
  const batchIds =
    result.batch_ids.length > 0
      ? result.batch_ids
      : result.batch_id !== null
        ? [result.batch_id]
        : [];
  const parts: string[] = [];
  if (result.document_id !== null) parts.push(`document #${result.document_id}`);
  if (batchIds.length === 1) {
    parts.push(`batch #${batchIds[0]}`);
  } else if (batchIds.length > 1) {
    parts.push(`batches #${batchIds.join(", #")}`);
  }
  if (parts.length === 0) return "";
  return ` (${parts.join(" · ")})`;
}

/**
 * The post-commit confirmation panel (user decision, 2026-12-21): what the
 * commit just did — the imported/skipped counts, every account label the
 * commit bound (with the account it bound to, flagged when the commit
 * auto-created it), and the batch/document references. Non-bank kinds keep
 * the plain one-line summary.
 *
 * Mortgage commits (user decision, 2026-12-22): when the commit carries a
 * ``schedule_suggestion`` the panel offers a one-step "Seed monthly
 * schedule" action — the §12.7f suggestion (now with the payoff horizon)
 * becomes a recurring schedule without navigating to Payments settings.
 */
function CommitConfirmation({
  itemKey,
  kind,
  result,
  onSeedSchedule,
  seedBusy,
  seedError,
}: {
  itemKey: string;
  kind: DocumentKind;
  result: DocumentCommitResult;
  onSeedSchedule?: (suggestion: MortgageSuggestion) => void;
  seedBusy?: boolean;
  seedError?: string | null;
}) {
  const bound = result.bound_accounts ?? [];
  const suggestion = result.schedule_suggestion ?? null;
  const mortgageOffer = kind === "mortgage" && suggestion !== null;
  if (!mortgageOffer && (kind !== "bank_statement" || bound.length === 0)) {
    return (
      <div className="space-y-1.5">
        <p className="text-sm text-muted-foreground">
          {describeCommit(kind, result)}
          {commitReference(result)}
        </p>
        {seedError !== null && (
          <p className="text-xs text-destructive">{seedError}</p>
        )}
      </div>
    );
  }
  if (mortgageOffer) {
    return (
      <div
        className="space-y-2 rounded-lg border bg-muted/30 p-3"
        data-testid={`commit-confirmation-${itemKey}`}
      >
        <p className="text-sm">
          {describeCommit(kind, result)}
          {commitReference(result)}
        </p>
        <p className="text-xs text-muted-foreground">
          The statement can seed a monthly payment schedule
          {suggestion !== null && suggestion.duration_months > 0
            ? ` (${suggestion.duration_months} months to payoff)`
            : " (open-ended)"}
          .
        </p>
        <div className="flex flex-wrap items-center gap-2">
          <Button
            type="button"
            size="sm"
            disabled={seedBusy}
            onClick={() =>
              onSeedSchedule?.(suggestion as MortgageSuggestion)
            }
          >
            <CalendarDays className="size-3.5" />
            {seedBusy ? "Seeding…" : "Seed monthly schedule"}
          </Button>
        </div>
        {seedError !== null && (
          <p className="text-xs text-destructive">{seedError}</p>
        )}
      </div>
    );
  }
  const autoCreated = result.warnings.filter((warning) =>
    warning.startsWith("Auto-created account "),
  );
  return (
    <div
      className="space-y-2 rounded-lg border bg-muted/30 p-3"
      data-testid={`commit-confirmation-${itemKey}`}
    >
      <p className="text-sm font-medium">
        {describeCommit(kind, result)}
        {commitReference(result)}
      </p>
      <p className="text-xs text-muted-foreground">
        Account binding confirmed — these statement accounts are now linked to
        their transactions:
      </p>
      <ul className="space-y-1">
        {bound.map((entry) => (
          <li
            key={entry.label}
            className="flex flex-wrap items-center gap-2 text-sm"
          >
            <span className="text-muted-foreground">{entry.label}</span>
            <span aria-hidden>→</span>
            <span className="font-medium">
              {accountDisplayName(entry.account)}
              {entry.account.account_number !== ""
                ? ` (${entry.account.account_number})`
                : ""}
            </span>
            {autoCreated.some((warning) => warning.includes(`'${entry.label}'`)) && (
              <Badge variant="secondary">
                <UserPlus className="size-3" />
                Auto-created
              </Badge>
            )}
          </li>
        ))}
      </ul>
      {autoCreated.length > 0 && (
        <p className="text-xs text-muted-foreground">
          Auto-created accounts were parsed from the statement labels —
          review and rename them any time in Banking settings.
        </p>
      )}
      {seedError !== null && (
        <p className="text-xs text-destructive">{seedError}</p>
      )}
    </div>
  );
}

/**
 * §12.7zxk: the read-only past-payments breakdown moved to the shared
 * ``components/mortgage/MortgagePaymentHistoryTable`` — the committed
 * statement's history renders there too (MortgageSummaryCard), so the
 * preview's table and the data-view's table can never drift.
 */

/**
 * §11.5b: mask a TIN/EIN with a reveal toggle. Display-only — the stored
 * value is untouched; the toggle state lives on the queue item.
 */
function MaskedTin({
  label,
  value,
  revealed,
  onToggle,
}: {
  label: string;
  value: string;
  revealed: boolean;
  onToggle: () => void;
}) {
  return (
    <div className="flex items-center justify-end gap-1">
      <span className="font-medium">{revealed ? value : maskTin(value)}</span>
      <Button
        type="button"
        size="icon"
        variant="ghost"
        className="size-6"
        aria-pressed={revealed}
        aria-label={revealed ? `Hide ${label}` : `Reveal ${label}`}
        onClick={onToggle}
      >
        {revealed ? (
          <EyeOff className="size-3.5" />
        ) : (
          <Eye className="size-3.5" />
        )}
      </Button>
    </div>
  );
}

/**
 * The bank rows grid's row identity: ``date|description`` — stable across
 * grid sorts (the raw ``fields.rows`` index drifts when the grid sorts or
 * re-renders, and duplicate rows keep distinct positions in the raw array).
 * Two raw rows can share the key (same date + description); both then carry
 * the same category choice, which the backend applies consistently.
 */
function bankRowKey(row: { date: string; description: string }): string {
  return `${row.date}|${row.description}`;
}

/**
 * Bank-statement preview columns: date/description/amount plus a Category
 * column (§12.7v — the per-row category override Select) and a Status column
 * rendering the preview's per-row duplicate/error flags (the same
 * imports-bridge status the CSV importer's grid shows). Errors win over
 * duplicates; a clean row renders an outline "Ready" badge.
 *
 * The Category override keys on the row's date + description (the raw
 * ``fields.rows`` alignment), not the AG Grid row index — the grid sorts
 * and the raw indices would drift out from under it.
 */
function bankRowStatus(row: BankRow): "ready" | "duplicate" | "error" {
  if (row.errors.length > 0) return "error";
  if (row.duplicate) return "duplicate";
  return "ready";
}

/**
 * §12.7zn: the statement rows grid's columns — Date/Description/Account
 * read only. The row-key contract is the same one ``commitFieldsFor``
 * reads at commit.
 *
 * §12.7zo: the Income source column — the user picks the deposit's source
 * (employer, client, person) while reviewing; the choice bulk-applies to
 * the selected rows and rides the commit's fields.rows through the imports
 * bridge (``source_id`` validated against the sources table).
 *
 * §12.7zzz15: the Category column + its in-cell dropdown LEFT the staged
 * grid — the staged stage is RAW + PURE derivations (the sign-driven
 * bucket/leg/source stay); the category is the mapping enrichment, so its
 * fix paths (the row-end Edit dialog) keep it and the processed grid
 * shows it.
 */
function makeBankPreviewColumns(options: {
  sourceOverrides: Record<string, number | null>;
  /** §12.7zxh: the row-end Edit dialog's per-row leg overrides — the
   *  user's choice renders in the Leg column (override wins over the
   *  derived stamp), the same contract the Source column uses. */
  legOverrides: Record<string, "outflow" | "inflow" | "transfer" | null>;
  sources: { id: number; name: string }[];
  onSourceOverride: (rowKey: string, sourceId: number | null) => void;
}): DataTableColumn<BankRow>[] {
  const sourceNames = [...options.sources]
    .sort((left, right) => left.name.localeCompare(right.name))
    .map((source) => ({ value: String(source.id), label: source.name }));
  return [
    {
      id: "date",
      header: "Date",
      accessor: (row) => row.date,
      cell: (row) => formatDate(row.date),
      width: "sm",
    },
    {
      id: "description",
      header: "Description",
      accessor: (row) => row.description,
    },
    {
      id: "account",
      header: "Account",
      accessor: (row) => row.account,
      width: "sm",
    },
    {
      id: "amount",
      header: "Amount",
      accessor: (row) => row.amount,
      cell: (row) => formatSignedMoney(row.amount),
      width: "sm",
    },
    {
      id: "source",
      header: "Source",
      accessor: (row) => {
        // §12.7zu: the user's override wins; without one the preview
        // shows the DERIVED source (the family-label match against the
        // existing sources — a duplicate row echoes the original
        // commit's source), so the grid is never silently "—". An
        // EXPLICIT null override (cleared to Unassigned) stays null —
        // the `in` check keeps "cleared" distinct from "unset".
        const key = bankRowKey(row);
        const id = key in options.sourceOverrides
          ? options.sourceOverrides[key]
          : row.sourceId;
        if (id === null || id === undefined) return "";
        return sourceNames.find((option) => option.value === String(id))
          ?.label ?? "";
      },
      width: "sm",
      edit: {
        kind: "select",
        options: [
          { value: "", label: "— unassigned —" },
          ...sourceNames,
        ],
        onCommit: (row, value) => {
          options.onSourceOverride(
            bankRowKey(row),
            value === "" ? null : Number(value),
          );
        },
      },
    },
    {
      // §12.7zs: the derive stage's tags — the preview shows the bucket +
      // transfer leg the commit will apply, before the user processes.
      // §12.7zzz15: the Category column LEFT this grid (the category is
      // the mapping enrichment; it rides the processed grid now) — the
      // raw + pure stage keeps the sign-driven tags only.
      id: "bucket",
      header: "Bucket",
      accessor: (row) => row.bucket ?? "",
      width: "sm",
      cell: (row) =>
        row.bucket === null ? (
          <span className="text-muted-foreground">untagged</span>
        ) : (
          <Badge variant="secondary">{row.bucket}</Badge>
        ),
    },
    {
      id: "leg",
      header: "Leg",
      accessor: (row) => {
        // §12.7zxh: the user's leg override (the row-end Edit dialog)
        // wins over the derived stamp — the override rides the commit,
        // so the preview must show it too (the reported "role not
        // reflected" bug).
        const key = bankRowKey(row);
        const leg =
          key in options.legOverrides ? options.legOverrides[key] : row.leg;
        return isPairedLeg(leg) ? "Paired" : "Unpaired";
      },
      width: "sm",
      cell: (row) => {
        const key = bankRowKey(row);
        const leg =
          key in options.legOverrides ? options.legOverrides[key] : row.leg;
        return isPairedLeg(leg) ? (
          <Badge variant="outline">Paired</Badge>
        ) : (
          <Badge variant="secondary">Unpaired</Badge>
        );
      },
    },
    {
      id: "status",
      header: "Status",
      width: "sm",
      cell: (row) => {
        const status = bankRowStatus(row);
        if (status === "error") {
          const errors = row.errors;
          const truncated =
            errors.length > 1
              ? `${errors[0]} (+${errors.length - 1} more)`
              : errors[0];
          return (
            <span className="inline-flex items-center gap-1 text-destructive" title={errors.join("\n")}>
              <TriangleAlert className="size-3.5 shrink-0" />
              <span className="truncate text-xs">{truncated}</span>
            </span>
          );
        }
        if (status === "duplicate") {
          return <Badge variant="warning">Duplicate</Badge>;
        }
        // §12.7zzz: a READY row's staged-table fix prompts ride alongside
        // the Ready badge — each flag's value IS the human wording
        // ("Unbound — pick or create an account", "No category — pick
        // one", "Untagged — bind an account first", the unpaired leg's
        // missing-counterpart note, "Unassigned"). The full map goes in
        // the title tooltip; the cell lists the flags compactly.
        const flagEntries = Object.entries(row.flags);
        if (flagEntries.length > 0) {
          const summary = flagEntries.map(([key]) => key).join(" · ");
          return (
            <span
              className="inline-flex items-center gap-1"
              title={flagEntries.map(([, text]) => text).join("\n")}
            >
              <Badge variant="outline">Ready</Badge>
              <span className="truncate text-xs text-muted-foreground">
                {summary}
              </span>
            </span>
          );
        }
        return <Badge variant="outline">Ready</Badge>;
      },
    },
  ];
}

export interface DocumentImportItemProps {
  /** The queued document (preview, edited fields and busy state live here). */
  item: DocumentQueueItem;
  /** True while this item's preview or commit request is in flight. */
  busy?: boolean;
  /** S1: the accounts available for bank-statement binding (Banking settings). */
  accounts?: Account[];
  /** §12.7v: the categories for the bank rows grid's Category override Select. */
  categories?: Category[];
  /** §12.7zo: income sources for the bank rows grid's Source override Select. */
  sources?: IncomeSource[];
  /** S1: bank-statement account binding update (label → account id or null). */
  onAccountSelectionChange?: (label: string, accountId: number | null) => void;
  /** The create-new flow: per-label draft open/close + edit (the commit
   *  creates the account from the draft when the label's draft is present). */
  onAccountDraftChange?: (
    label: string,
    entry: { draft: AccountDraft; open: boolean } | undefined,
  ) => void;
  /** §12.7v: bank-statement per-row category override (row key → category;
   *  "" clears back to the suggested category). */
  onRowCategoryOverride?: (rowKey: string, category: string) => void;
  /** §12.7zo: bank-statement per-row income-source override (row key →
   *  source id; null clears back to unassigned). */
  onRowSourceOverride?: (rowKey: string, sourceId: number | null) => void;
  /** §12.7zp: the Edit Selected dialog's per-row account re-link (row key
   *  ``date|description`` → accounts row id; null = the group's binding
   *  applies). */
  onRowAccountOverride?: (rowKey: string, accountId: number | null) => void;
  /** §12.7zr: the Edit Selected dialog's per-row transfer-leg override
   *  (row key → the row's leg; null = the plan's auto-pair derivation). */
  onRowLegOverride?: (
    rowKey: string,
    leg: "outflow" | "inflow" | "transfer" | null,
  ) => void;
  /** §12.7zzz16: the edit dialogs' per-row bucket override (row key → the
   *  bucket; null = the derive stage's sign/kind derivation applies). */
  onRowBucketOverride?: (
    rowKey: string,
    bucket: "deposit" | "payment" | "loan" | null,
  ) => void;
  /** §12.7zv: seed one accepted AI proposal from the processed stage — the
   *  parent POSTs the accept endpoint, refetches the category list when the
   *  accept created one, then re-processes so the plan reflects the new
   *  rule. The card's pre-process ask/accept flow retired into this
   *  post-process panel. */
  onAcceptSuggestion?: (suggestion: AiCategorySuggestion) => void;
  /** True while this item's commit request is in flight (the create form's
   *  buttons disable with it). */
  createBusy?: boolean;
  /** Re-previews with an explicit kind (the parent resets the item state). */
  onChangeKind: (kind: DocumentKind) => void;
  /** Re-runs the failed preview/commit. */
  onRetry: () => void;
  /** Removes the item from the queue (pre-commit only). */
  onRemove: () => void;
  /** Editable-field form state update (keyed by the field key). */
  onEditedFieldChange: (key: string, value: string) => void;
  /** §11.5b TIN/EIN reveal toggle. */
  onToggleTin: () => void;
  /** Commits the item's edited fields via the parent's runner. */
  onCommit: () => void;
  /** §12.7zp: sends the statement's rows to processing — the parent runs
   *  the dry-run POST (``/api/documents/process``) and stores the plan on
   *  the item; the processed grid renders from it. */
  onProcess?: () => void;
  /**
   * §12.7zxc: the duplicate-document ask's answers. The ask fires in the
   * ``checking`` state (the fingerprint-only duplicate check ran, the
   * extraction has NOT): "Keep & extract" routes through the parent to
   * re-run the preview (the extraction starts); "Discard" drops the item
   * (already imported: the same file fingerprint committed before).
   */
  onKeepDuplicate?: () => void;
  /** §12.7zxc: the ask's Discard answer (removes the item from the queue). */
  onDiscardDuplicate?: () => void;
  /**
   * §12.7f follow-up: seeds the mortgage schedule from the commit's
   * schedule suggestion (the confirmation panel's one-step action).
   */
  onSeedSchedule?: (suggestion: MortgageSuggestion) => void;
}

/**
 * §12.2 hub: the review UI of one queued document — the review half of the
 * deleted `DocumentUploadCard`, fully controlled by the parent queue. Kind
 * override, duplicate/warning review, the editable field form (with the
 * masked TIN/EIN row), the bank-statement rows grid, Commit/Retry/Remove and
 * the commit result summary all route through the parent's callbacks.
 */
export function DocumentImportItem({
  item,
  busy = false,
  accounts = [],
  categories = [],
  sources = [],
  onAccountSelectionChange,
  onAccountDraftChange,
  onRowCategoryOverride,
  onRowSourceOverride,
  onRowAccountOverride,
  onRowLegOverride,
  onRowBucketOverride,
  onAcceptSuggestion,
  createBusy = false,
  onChangeKind,
  onRetry,
  onRemove,
  onEditedFieldChange,
  onToggleTin,
  onCommit,
  onProcess,
  onSeedSchedule,
  onKeepDuplicate,
  onDiscardDuplicate,
}: DocumentImportItemProps) {
  const preview = item.preview;
  const kind = item.kind ?? preview?.kind ?? null;
  const bankRowsList =
    preview !== null && kind === "bank_statement"
      ? bankRows(preview.fields)
      : [];
  /** The create-new flow: a label's draft entry holds ``{ draft, open }``.
   *  ``open: true`` = the form is showing (the entry is the form's live
   *  state); ``open: false`` = a SAVED draft — the form hides behind an
   *  Edit button and the draft creates an account at commit. */
  const accountDrafts = item.accountDrafts ?? {};
  function savedDraftFor(label: string): AccountDraft | undefined {
    const entry = accountDrafts[label];
    return entry !== undefined && !entry.open ? entry.draft : undefined;
  }
  function isDraftOpen(label: string): boolean {
    const entry = accountDrafts[label];
    return entry !== undefined && entry.open;
  }
  /** The parser's pre-fill for a label with no saved draft yet (the form
   *  seeds itself from this on first open). §12.7zf: the preview's
   *  ``suggested_kinds`` (the statement's own product/type words) wins
   *  over the parser's default — a digits-only BOA label ("3340 2895
   *  5110") carries no kind keyword, so the suggestion is the only signal
   *  the create form gets. */
  function parsedSeedFor(label: string, index: number): AccountDraft {
    const parsed = parseAccountLabel(label);
    const suggested = preview?.suggested_kinds?.[index] ?? null;
    return {
      institution: parsed?.institution ?? "",
      kind: (suggested ?? parsed?.kind ?? "checking") as AccountKind,
      account_number: parsed?.account_number ?? "",
      label: parsed?.label ?? label,
      display_name: "",
    };
  }
  /** §12.7v: the category names for the rows grid's override Selects. */
  const categoryNames = useMemo(
    () => categories.map((category) => category.name),
    [categories],
  );
  /** §12.7v: the per-row category overrides — the rows grid's Category
   *  column keys them by ``date|description`` (stable across grid sorts). */
  const rowCategoryOverrides = item.rowCategoryOverrides ?? {};
  /** §12.7zo: the per-row income-source overrides (same row-key contract). */
  const rowSourceOverrides = item.rowSourceOverrides ?? {};
  /** §12.7zxh: the per-row leg overrides (same row-key contract) — the
   *  Leg column renders the user's choice, not just the derived stamp. */
  const rowLegOverrides = item.rowLegOverrides ?? {};
  const rowBucketOverrides = item.rowBucketOverrides ?? {};
  /** §12.7zw-next: the row-end Edit dialog's state (§12.7zxc: the
   *  duplicate ask's answer routes through the parent's handlers — the
   *  ``checking`` status IS the answer gate). */
  const [editingRow, setEditingRow] = useState<BankRow | null>(null);
  /** The saved draft's display name (the precedence rule applied to the
   *  draft's own fields — no account row exists yet). */
  function draftDisplayName(draft: AccountDraft): string {
    const name = draft.display_name.trim();
    if (name !== "") return name;
    if (draft.label.trim() !== "") return draft.label.trim();
    return draft.institution.trim() !== ""
      ? draft.institution.trim()
      : draft.account_number.trim();
  }
  /** Open the form (the "New account…" / "Edit" buttons) — always from a
   *  fresh parse of the label, so re-editing starts clean. */
  function openDraft(label: string, index: number) {
    onAccountDraftChange?.(label, {
      draft: parsedSeedFor(label, index),
      open: true,
    });
  }
  /** §12.7zxc: the duplicate ask fires in the ``checking`` state — the
   *  fingerprint-only duplicate check ran, the extraction has NOT. The
   *  item's ``duplicateInfo`` carries the prior import's filename. */
  const duplicateAsk =
    item.status === "checking" &&
    item.duplicateInfo !== null &&
    item.duplicateInfo.duplicate;
  // Every editable value must be a valid whole number/decimal/empty before
  // the commit fires; `commitFieldsFor` returns null otherwise. Derived
  // inline (not stored state) so re-previews with a new kind re-validate.
  const commitBlocked =
    preview === null ||
    kind === null ||
    commitFieldsFor(kind, item.editedFields, preview.fields) === null;

  function attemptCommit() {
    if (kind === null) return;
    onCommit();
  }

  /** §12.7zxc: the duplicate ask's answers — "Keep & extract" routes to
   *  the parent's keep handler (the extraction starts), "Discard" drops the
   *  item (already imported: the same file fingerprint committed before). */
  function answerDuplicate(choice: "keep" | "discard") {
    if (choice === "keep") onKeepDuplicate?.();
    else onDiscardDuplicate?.();
  }

  /** §12.7zw-next: the row-end Edit dialog's Apply — the row's own
   *  ``date|description`` key routes the non-null choices through the
   *  parent's per-row override handlers (same contract the in-cell
   *  editors use). */
  function applyRowEdit(row: BankRow, choice: PreviewRowEditChoice): void {
    const rowKey = bankRowKey(row);
    if (choice.category !== null) onRowCategoryOverride?.(rowKey, choice.category);
    if (choice.sourceId !== null) onRowSourceOverride?.(rowKey, choice.sourceId);
    if (choice.accountId !== null) onRowAccountOverride?.(rowKey, choice.accountId);
    if (choice.leg !== null) onRowLegOverride?.(rowKey, choice.leg);
    if (choice.bucket !== null) {
      // §12.7zzz16: "none" is the explicit untagged — it rides as null
      // (the plan's bucket derivation stays out; the commit stamps null).
      onRowBucketOverride?.(rowKey, choice.bucket === "none" ? null : choice.bucket);
    }
    setEditingRow(null);
  }

  /** The row-end Edit dialog's pre-selections: the row's OWN effective
   *  values (the override wins over the derived category/source; the
   *  statement-level bindings seed the account). */
  function rowEditSeed(row: BankRow): PreviewRowEditChoice {
    const key = bankRowKey(row);
    const category =
      rowCategoryOverrides[key] !== undefined
        ? rowCategoryOverrides[key]
        : row.category;
    const sourceId =
      key in rowSourceOverrides ? rowSourceOverrides[key] : row.sourceId;
    // The per-row re-link wins; else the label's statement binding (the
    // preview's account_matches for the row's label, if any).
    const label = row.account;
    const labelIndex = (preview?.account_labels ?? []).indexOf(label);
    const labelMatch =
      labelIndex >= 0 ? (preview?.account_matches?.[labelIndex] ?? null) : null;
    const accountId =
      item.rowAccountOverrides?.[key] !== undefined
        ? item.rowAccountOverrides[key]
        : item.accountSelections[label] !== undefined
          ? item.accountSelections[label]
          : labelMatch !== null
            ? labelMatch.id
            : null;
    return {
      category: category ?? null,
      sourceId: sourceId ?? null,
      accountId: accountId ?? null,
      // §12.7zxh: the leg override wins over the derived stamp — the
      // dialog pre-fills the row's OWN effective value (same contract
      // as the Category/Source/Account pre-selections above).
      leg:
        key in rowLegOverrides
          ? rowLegOverrides[key]
          : row.leg ?? null,
      // §12.7zzz16: the bucket override wins over the derived tag — the
      // dialog pre-fills the row's OWN effective bucket ("none" = the
      // row is untagged, or the user cleared it).
      bucket:
        key in rowBucketOverrides
          ? rowBucketOverrides[key] ?? "none"
          : (row.bucket as "deposit" | "payment" | "loan" | null) ?? "none",
    };
  }

  /** What the card's Commit button will do, stated on the button itself:
   *  a SAVED draft means "create the account and commit"; otherwise the
   *  plain commit (bound or unbound per the panel's choices). */
  const commitLabel = (() => {
    if (item.status === "committing") return "Saving…";
    const savedCount = Object.values(item.accountDrafts ?? {}).filter(
      (entry) => !entry.open,
    ).length;
    if (savedCount > 0) {
      return savedCount === 1
        ? "Create account & commit"
        : `Create ${savedCount} accounts & commit`;
    }
    return "Commit";
  })();

  /** §12.7zzz22 (slice 22): the same action for the SCALAR kinds, stated
   *  on the in-form button ("Confirm & import") — the edit form IS the
   *  confirmation surface, so the label names the action where the user
   *  checks the values. The saved-draft wording only exists for bank
   *  statements (the create-new flow), so the scalar label is fixed. */
  const confirmLabel = (() => {
    if (item.status === "committing") return "Saving…";
    return "Confirm & import";
  })();

  /** §12.7zzz22 (slice 22): the read-only echo of the STRIPPED source
   *  lines — the text the extraction actually saw (the preview's
   *  ``stripped_text``; a page that stripped to nothing already kept its
   *  original, so the echo never renders empty when the document had
   *  content). Collapsed by default: a statement's data lines can run
   *  hundreds of rows, and the user opens it to verify. */
  const [strippedOpen, setStrippedOpen] = useState(false);
  const strippedText = preview?.stripped_text ?? "";

  const body = () => {
    // The mortgage preview's past-payments breakdown (empty when the
    // statement carries no ``payment_history`` — the table hides itself).
    const paymentHistoryRows =
      preview !== null && kind === "mortgage"
        ? mortgagePaymentRows(preview.fields)
        : [];
    // §12.7zxn: the preview's Transaction Activity lines (same hide-when-
    // empty contract).
    const activityRows =
      preview !== null && kind === "mortgage"
        ? mortgageActivityRows(preview.fields)
        : [];
    if (item.status === "checking") {
      return (
        <LoadingState
          label={
            duplicateAsk
              ? "Duplicate check done — awaiting your answer…"
              : "Checking for duplicates…"
          }
        />
      );
    }
    if (item.status === "previewing") {
      return <LoadingState label="Extracting…" />;
    }
    if (item.status === "error" && preview === null) {
      return (
        <div className="space-y-3">
          <Alert variant="destructive">
            <TriangleAlert className="size-4" />
            <AlertTitle>Preview failed</AlertTitle>
            <AlertDescription>{item.error ?? "Unknown error."}</AlertDescription>
          </Alert>
          <div className="flex flex-wrap items-center gap-2">
            <Button type="button" onClick={onRetry} disabled={busy}>
              <RefreshCw className="size-3.5" />
              Retry
            </Button>
            <Button
              type="button"
              variant="ghost"
              onClick={onRemove}
              disabled={busy}
            >
              <Trash2 className="size-3.5" />
              Remove
            </Button>
          </div>
        </div>
      );
    }
    if (preview === null) {
      return (
        <EmptyState
          title="No preview yet"
          description="This document has not been extracted. Retry the preview to continue."
        />
      );
    }

    const editInvalid =
      kind !== null &&
      commitFieldsFor(kind, item.editedFields, preview.fields) === null;

    return (
      <div className="space-y-5">
        <div className="grid gap-4 sm:grid-cols-2">
          {kind !== null && (
            <div className="space-y-1.5">
              <Label htmlFor={`document-kind-${item.key}`}>Document type</Label>
              <Select
                value={kind}
                onValueChange={(value) => onChangeKind(value as DocumentKind)}
                disabled={busy}
              >
                <SelectTrigger id={`document-kind-${item.key}`}>
                  <SelectValue placeholder="Document type" />
                </SelectTrigger>
                <SelectContent>
                  {DOCUMENT_KINDS.map((value) => (
                    <SelectItem key={value} value={value}>
                      {kindLabel(value)}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
          )}
          <div className="space-y-1.5">
            <span className="text-sm text-muted-foreground">Status</span>
            <p className="text-sm font-medium">{queueStatusLabel(item.status)}</p>
          </div>
        </div>

        <div className="flex flex-wrap gap-2">
          {kind !== null && (
            <Badge variant="outline">
              {kindLabel(kind)} · {preview.filename}
            </Badge>
          )}
          <Badge variant="secondary">
            {preview.page_count} page{preview.page_count === 1 ? "" : "s"}
          </Badge>
          {preview.duplicate && (
            <Badge variant="warning">
              Matches previously imported "{preview.duplicate_of ?? "file"}"
            </Badge>
          )}
          {preview.source === "pdf-ocr" && preview.ocr_confidence !== null && (
            <Badge variant="outline">
              OCR confidence {formatPercent(preview.ocr_confidence)}
            </Badge>
          )}
        </div>

        {preview.ocr_confidence !== null && (
          <p className="text-xs text-muted-foreground">
            OCR confidence: {formatPercent(preview.ocr_confidence)}
          </p>
        )}

        {preview.warnings.length > 0 && (
          <Alert variant="warning">
            <TriangleAlert className="size-4" />
            <AlertTitle>Preview warnings</AlertTitle>
            <AlertDescription>
              <ul className="list-disc space-y-1 pl-4">
                {preview.warnings.map((warning, index) => (
                  <li key={`${index}-${warning}`}>{warning}</li>
                ))}
              </ul>
            </AlertDescription>
          </Alert>
        )}

        {item.status === "error" && (
          <Alert variant="destructive">
            <TriangleAlert className="size-4" />
            <AlertTitle>Commit failed</AlertTitle>
            <AlertDescription>{item.error ?? "Unknown error."}</AlertDescription>
          </Alert>
        )}

        {kind === "bank_statement" ? (
          <div className="space-y-3">
            <div className="grid gap-x-6 gap-y-1.5 rounded-lg border bg-muted/30 p-3 text-sm sm:grid-cols-2">
              {editableKeysFor(kind).map((key) => (
                <div
                  key={key}
                  className="flex items-center justify-between gap-3"
                >
                  <Label
                    htmlFor={`document-field-${item.key}-${key}`}
                    className="text-muted-foreground"
                  >
                    {editableFieldLabel(key)}
                  </Label>
                  <Input
                    id={`document-field-${item.key}-${key}`}
                    className="h-8 w-56 text-right"
                    value={item.editedFields[key] ?? ""}
                    onChange={(event) =>
                      onEditedFieldChange(key, event.target.value)
                    }
                    disabled={busy}
                  />
                </div>
              ))}
            </div>
            {(preview.account_labels ?? []).length > 0 &&
              onAccountSelectionChange !== undefined && (
                <div className="space-y-2 rounded-lg border bg-muted/30 p-3">
                  <p className="text-sm font-medium">
                    Bind statement accounts (S1)
                  </p>
                  <p className="text-xs text-muted-foreground">
                    Each extracted account is matched to an existing banking
                    account by its number; unmatched labels stay unbound until
                    you choose one, create a new account here, or let the
                    commit auto-create one from the label.
                  </p>
                  <div className="grid gap-x-6 gap-y-2 sm:grid-cols-2">
                    {(preview.account_labels ?? []).map((label, index) => {
                      const saved = savedDraftFor(label);
                      const formOpen = isDraftOpen(label);
                      // §12.7zzz22 (slice 22): the badge's match answer is
                      // the RE-RESOLVED one when the label was edited —
                      // ``matchSuggestions`` carries what
                      // POST /api/documents/match-label answered for the
                      // edited text; absent/null entries fall back to the
                      // preview's own extraction match.
                      const previewMatch = preview.account_matches?.[index] ?? null;
                      const suggestionEntry = item.matchSuggestions?.[label];
                      const reResolved = suggestionEntry !== undefined;
                      const match = reResolved ? suggestionEntry : previewMatch;
                      const selection =
                        item.accountSelections[label] ??
                        (match !== null ? match.id : null);
                      return (
                        <div
                          key={label}
                          className="flex flex-col gap-1"
                        >
                          <Label
                            htmlFor={`account-select-${item.key}-${index}`}
                            className="text-muted-foreground"
                          >
                            {label}
                          </Label>
                          {formOpen ? (
                            <AccountCreateForm
                              idPrefix={`account-new-${item.key}-${index}`}
                              draft={
                                accountDrafts[label] !== undefined
                                  ? accountDrafts[label].draft
                                  : parsedSeedFor(label, index)
                              }
                              onChange={(next) =>
                                onAccountDraftChange?.(label, {
                                  draft: next,
                                  open: true,
                                })
                              }
                              onSubmit={(filled) => {
                                // "Save draft" SAVES the form's current
                                // state — the form hides behind an Edit
                                // button and the card's contextual Commit
                                // ("Create account & commit") creates the
                                // account with the rows.
                                onAccountDraftChange?.(label, {
                                  draft: filled,
                                  open: false,
                                });
                              }}
                              onCancel={() =>
                                onAccountDraftChange?.(
                                  label,
                                  saved !== undefined
                                    ? { draft: saved, open: false }
                                    : undefined,
                                )
                              }
                              busy={createBusy || busy}
                              submitLabel="Save draft"
                              labelHint="Saves the draft — the Commit button below creates the account and imports the rows."
                            />
                          ) : saved !== undefined ? (
                            <div className="flex flex-col gap-1.5">
                              <div className="flex flex-wrap items-center gap-2">
                                <p className="text-xs text-muted-foreground">
                                  New account:{" "}
                                  <span className="font-medium text-foreground">
                                    {draftDisplayName(saved)}
                                  </span>{" "}
                                  {saved.account_number !== "" &&
                                    `(${saved.account_number})`}{" "}
                                  — the commit creates it.
                                </p>
                                <Button
                                  type="button"
                                  size="sm"
                                  variant="outline"
                                  onClick={() => openDraft(label, index)}
                                >
                                  Edit
                                </Button>
                                <Button
                                  type="button"
                                  size="sm"
                                  variant="ghost"
                                  onClick={() =>
                                    onAccountDraftChange?.(label, undefined)
                                  }
                                  aria-label={`Remove the new-account draft for ${label}`}
                                >
                                  Remove
                                </Button>
                              </div>
                            </div>
                          ) : (
                            <div className="flex flex-col gap-1.5">
                              {match !== null && (
                                <div className="flex flex-wrap items-center gap-2 rounded-md border bg-background/60 px-2 py-1.5">
                                  <Badge
                                    variant="secondary"
                                    className="gap-1 text-xs"
                                  >
                                    <CircleCheck className="size-3" />
                                    Matched
                                  </Badge>
                                  <p className="text-xs text-muted-foreground">
                                    {label} →{" "}
                                    <span className="font-medium text-foreground">
                                      {accountDisplayName(match)}
                                      {match.account_number !== ""
                                        ? ` (${match.account_number})`
                                        : ""}
                                    </span>{" "}
                                    — {reResolved ? "re-matched after the label edit" : "pre-selected below"}
                                    ; change it in the list or leave unbound.
                                  </p>
                                </div>
                              )}
                              {reResolved && match === null && (
                                <p className="text-xs text-muted-foreground">
                                  The edited label matches no account — pick
                                  one in the list, create one, or leave the
                                  label unbound.
                                </p>
                              )}
                              <div className="flex flex-wrap items-center gap-2">
                                <Select
                                  value={
                                    selection === null
                                      ? UNBOUND_VALUE
                                      : String(selection)
                                  }
                                  onValueChange={(value) =>
                                    onAccountSelectionChange(
                                      label,
                                      value === UNBOUND_VALUE ? null : Number(value),
                                    )
                                  }
                                >
                                  <SelectTrigger
                                    id={`account-select-${item.key}-${index}`}
                                    className="h-8 w-56"
                                    aria-label={`Bind ${label} to an account`}
                                  >
                                    <SelectValue placeholder="Choose account" />
                                  </SelectTrigger>
                                  <SelectContent>
                                    <SelectItem value={UNBOUND_VALUE}>
                                      Leave unbound
                                    </SelectItem>
                                    {accounts.map((account) => (
                                      <SelectItem
                                        key={account.id}
                                        value={String(account.id)}
                                      >
                                        {accountDisplayName(account)}
                                        {account.account_number !== ""
                                          ? ` (${account.account_number})`
                                          : ""}
                                      </SelectItem>
                                    ))}
                                  </SelectContent>
                                </Select>
                                <Button
                                  type="button"
                                  size="sm"
                                  variant="outline"
                                  onClick={() => openDraft(label, index)}
                                >
                                  New account…
                                </Button>
                              </div>
                              {selection !== null && (
                                <p className="text-xs text-muted-foreground">
                                  Binding to{" "}
                                  {(() => {
                                    const bound = accounts.find(
                                      (account) => account.id === selection,
                                    );
                                    return bound
                                      ? accountDisplayName(bound) +
                                          (bound.account_number !== ""
                                            ? ` (${bound.account_number})`
                                            : "")
                                      : "";
                                  })()}
                                  {" — choose another in the list."}
                                </p>
                              )}
                            </div>
                          )}
                        </div>
                      );
                    })}
                  </div>
                </div>
              )}
            {item.processed !== null ? (
              <ProcessedGrid
                rows={item.processed.rows}
                importable={item.processed.importable}
                duplicates={item.processed.duplicates}
                transfersCreated={item.processed.transfers_created}
                warnings={item.processed.warnings}
                suggestions={item.processed.suggestions ?? []}
                suggestError={item.processed.suggest_error ?? ""}
                onAcceptSuggestion={onAcceptSuggestion}
                accounts={accounts}
                categories={categoryNames}
                sources={sources}
                onEdit={(lines, choice) => {
                  // The plan rows' lines are the STATEMENT-level row
                  // indexes (row 0 → line 2): the row key is the preview
                  // row's own ``date|description`` at index ``line - 2``.
                  for (const line of lines) {
                    const row = bankRowsList[line - 2];
                    if (row === undefined) continue;
                    const rowKey = bankRowKey(row);
                    if (choice.category !== null)
                      onRowCategoryOverride?.(rowKey, choice.category);
                    if (choice.sourceId !== undefined)
                      onRowSourceOverride?.(rowKey, choice.sourceId);
                    if (choice.accountId !== undefined)
                      onRowAccountOverride?.(rowKey, choice.accountId);
                    // §12.7zr: the leg override rides the same path
                    // (null = keep each row's own derived leg).
                    if (choice.leg !== undefined)
                      onRowLegOverride?.(rowKey, choice.leg);
                    // §12.7zzz16: the bucket override rides the same path
                    // ("none" = the explicit untagged; null = keep each
                    // row's own derived bucket).
                    if (choice.bucket !== undefined && choice.bucket !== null)
                      onRowBucketOverride?.(
                        rowKey,
                        choice.bucket === "none" ? null : choice.bucket,
                      );
                  }
                  onProcess?.();
                }}
                rowKeyOf={(row: ProcessedRow) => row.line}
              />
            ) : (
              <DataTable<BankRow>
                data={bankRowsList}
                columns={makeBankPreviewColumns({
                  sourceOverrides: rowSourceOverrides,
                  legOverrides: rowLegOverrides,
                  sources,
                  onSourceOverride: (rowKey, sourceId) =>
                    onRowSourceOverride?.(rowKey, sourceId),
                })}
                height={420}
                // §12.7zzz17: the import grid's review flow wants whole
                // statements on screen — the wider page sizes join the
                // default 10/25/50.
                pageSizes={[10, 25, 50, 100]}
                emptyMessage="No transaction rows were found in this statement."
                editable
                onBulkApply={(rows, columnId, value) => {
                  if (columnId === "source") {
                    for (const row of rows)
                      onRowSourceOverride?.(
                        bankRowKey(row),
                        value === "" ? null : Number(value),
                      );
                    return Promise.resolve();
                  }
                  return Promise.resolve();
                }}
                getRowId={(row) => bankRowKey(row)}
                onRowEdit={setEditingRow}
              />
            )}
          </div>
        ) : (
          <div className="space-y-3">
            <form
              className="grid gap-x-6 gap-y-2 rounded-lg border bg-muted/30 p-3 text-sm sm:grid-cols-2"
              onSubmit={(event) => {
                event.preventDefault();
                attemptCommit();
              }}
            >
              {kind !== null &&
                editableKeysFor(kind).map((key) => {
                  const label = editableFieldLabel(key);
                  const inputId = `document-field-${item.key}-${key}`;
                  const isTin = key === "ein" || key === "tin";
                  const value = item.editedFields[key] ?? "";
                  return (
                    <div
                      key={key}
                      className="flex items-center justify-between gap-3"
                    >
                      <Label htmlFor={inputId} className="text-muted-foreground">
                        {label}
                      </Label>
                      {isTin ? (
                        <MaskedTin
                          label={label}
                          value={value}
                          revealed={item.tinRevealed}
                          onToggle={onToggleTin}
                        />
                      ) : (
                        <Input
                          id={inputId}
                          className="h-8 w-56 text-right"
                          inputMode={
                            key === "statement_date" ? "numeric" : undefined
                          }
                          value={value}
                          onChange={(event) =>
                            onEditedFieldChange(key, event.target.value)
                          }
                        />
                      )}
                    </div>
                  );
                })}
              {editInvalid && (
                <p className="sm:col-span-2 text-xs text-destructive">
                  One or more values are not valid — numbers and decimals only
                  (e.g. 85000.00); empty clears the field.
                </p>
              )}
              {/* §12.7zzz22 (slice 22): the edit form IS the confirmation
                  surface — "Confirm & import" sits beside the values it
                  commits (the same single commit action the bottom row's
                  button used to be; the bottom Commit button is gone for
                  these kinds). */}
              {item.status !== "committed" && (
                <div className="sm:col-span-2 flex justify-end">
                  <Button
                    type="submit"
                    disabled={busy || commitBlocked}
                  >
                    {item.status === "committing" ? (
                      <RefreshCw className="size-3.5 animate-spin" />
                    ) : (
                      <Upload className="size-3.5" />
                    )}
                    {confirmLabel}
                  </Button>
                </div>
              )}
            </form>
            {strippedText !== "" && (
              <div className="rounded-lg border bg-muted/30 p-3">
                <button
                  type="button"
                  className="flex w-full items-center justify-between gap-2 text-sm font-medium"
                  onClick={() => setStrippedOpen((open) => !open)}
                  aria-expanded={strippedOpen}
                  aria-controls={`stripped-echo-${item.key}`}
                >
                  <span>Source text the extraction read</span>
                  <span className="text-xs font-normal text-muted-foreground">
                    {strippedOpen ? "Hide" : "Show"}
                  </span>
                </button>
                {strippedOpen && (
                  <pre
                    id={`stripped-echo-${item.key}`}
                    className="mt-2 max-h-72 overflow-auto whitespace-pre-wrap break-words rounded-md border bg-background/60 p-2 text-xs text-muted-foreground"
                  >
                    {strippedText}
                  </pre>
                )}
              </div>
            )}
            {kind === "mortgage" && (
              <>
                <MortgagePaymentHistoryTable rows={paymentHistoryRows} />
                <MortgageActivityTable rows={activityRows} />
              </>
            )}
          </div>
        )}

        {item.commitResult !== null && (
          <CommitConfirmation
            itemKey={item.key}
            kind={preview.kind}
            result={item.commitResult}
            onSeedSchedule={onSeedSchedule}
            seedBusy={item.seedBusy}
            seedError={item.seedBusy ? null : null}
          />
        )}

        <div className="flex flex-wrap items-center gap-2">
          {kind === "bank_statement" &&
            preview !== null &&
            onProcess !== undefined && (
              // §12.7zzz3: the Process button BRANCHES on the visible table —
              // on the STAGED table it sends the rows to processing; once the
              // PROCESSED table shows it re-processes (the plan rebuilds from
              // the current override state — the re-process loop the
              // Edit-Selected flow and the suggestion accept already use).
              <Button
                type="button"
                variant="outline"
                onClick={onProcess}
                disabled={busy}
              >
                {item.status === "processing" ? (
                  <RefreshCw className="size-3.5 animate-spin" />
                ) : (
                  <Upload className="size-3.5" />
                )}
                {item.status === "processing"
                  ? "Processing…"
                  : item.processed !== null
                    ? "Re-process"
                    : "Send to Processing"}
              </Button>
            )}
          {/* §12.7zzz3: the Commit button renders ONLY on the processed
              table for bank statements (the staged table's job is fixing
              the flags, the processed table's job is importing the plan).
              §12.7zzz22 (slice 22): the scalar kinds (W-2 / 1099 /
              mortgage) confirm through the "Confirm & import" button
              INSIDE their field form — the edit form IS the confirmation
              surface, so the bottom row keeps no separate Commit for
              them. */}
          {kind === "bank_statement" &&
            item.processed !== null &&
            item.status !== "committed" && (
              <Button
                type="button"
                onClick={attemptCommit}
                disabled={busy || commitBlocked}
              >
                {item.status === "committing" ? (
                  <RefreshCw className="size-3.5 animate-spin" />
                ) : (
                  <Upload className="size-3.5" />
                )}
                {commitLabel}
              </Button>
            )}
          {item.status === "error" && (
            <Button type="button" onClick={onRetry} disabled={busy}>
              <RefreshCw className="size-3.5" />
              Retry
            </Button>
          )}
          {item.status !== "committed" && (
            <Button
              type="button"
              variant="ghost"
              onClick={onRemove}
              disabled={busy}
            >
              <Trash2 className="size-3.5" />
              Remove
            </Button>
          )}
        </div>
      </div>
    );
  };

  return (
    <Card>
      <CardHeader className="flex-row items-start justify-between gap-3">
        <div className="min-w-0 space-y-1">
          <CardTitle className="flex items-center gap-2">
            <Upload className="size-4 shrink-0" />
            <span className="truncate font-mono text-sm" title={item.path}>
              {item.path}
            </span>
          </CardTitle>
          <CardDescription>
            {kind !== null ? kindLabel(kind) : "Document"} ·{" "}
            {queueStatusLabel(item.status)}
          </CardDescription>
        </div>
      </CardHeader>
      <CardContent className="space-y-4">
        {duplicateAsk && item.duplicateInfo !== null && (
          <Alert variant="warning">
            <TriangleAlert className="size-4" />
            <AlertTitle>Duplicate document</AlertTitle>
            <AlertDescription>
              <p>
                This document matches previously imported
                {item.duplicateInfo.duplicate_of !== null
                  ? ` "${item.duplicateInfo.duplicate_of}"`
                  : " file"}
                . Extract anyway?
              </p>
              <div className="mt-2 flex flex-wrap gap-2">
                <Button
                  type="button"
                  size="sm"
                  onClick={() => answerDuplicate("keep")}
                >
                  Keep & extract
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  onClick={() => answerDuplicate("discard")}
                >
                  Discard (already imported)
                </Button>
              </div>
            </AlertDescription>
          </Alert>
        )}
        {body()}
      </CardContent>
      {editingRow !== null && (
        <PreviewRowEditDialog
          title="Edit row"
          subtitle={`${editingRow.date} · ${editingRow.description} · ${editingRow.amount}`}
          initial={rowEditSeed(editingRow)}
          categories={categoryNames}
          accounts={accounts}
          sources={sources}
          onApply={(choice) => applyRowEdit(editingRow, choice)}
          onCancel={() => setEditingRow(null)}
        />
      )}
    </Card>
  );
}