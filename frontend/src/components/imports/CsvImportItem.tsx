import { useState } from "react";
import { RefreshCw, Trash2, TriangleAlert, Upload } from "lucide-react";
import { toast } from "sonner";

import { LoadingState } from "@/components/common/States";
import { DataTable, type DataTableColumn } from "@/components/grid/DataTable";
import { ProcessedGrid } from "@/components/imports/ProcessedGrid";
import { Badge } from "@/components/ui/badge";
import { Field } from "@/components/forms/Field";
import { AccountCreateForm, emptyAccountDraft } from "@/components/forms/AccountCreateForm";
import type { AccountDraft } from "@/components/forms/AccountCreateForm";
import { CategoryMappingPanel } from "@/components/imports/CategoryMappingPanel";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { api } from "@/lib/api";
import { accountDisplayName, parseAccountLabel } from "@/lib/accounts";
import {
  buildCommitRows,
  categorySourceBadgeVariant,
  categorySourceLabel,
  importSummary,
  invalidRows,
  isPairedLeg,
  newCategoryRows,
  rowStatus,
  rowStatusLabel,
  rowStatusBadgeVariant,
} from "@/lib/imports";
import type { CsvQueueItem } from "@/lib/importQueue";
import { queueStatusLabel } from "@/lib/importQueue";
import {
  PreviewRowEditDialog,
  type PreviewRowEditChoice,
} from "@/components/imports/PreviewRowEditDialog";
import { formatDate, formatSignedMoney } from "@/lib/format";
import type {
  AiCategorySuggestion,
  Category,
  ImportAliasesResponse,
  ImportPreviewRow,
  Account,
  IncomeSource,
} from "@/types";

/**
 * §12.7zn: the preview grid's columns — Line/Date/Description/Amount read
 * only; Category is an in-cell dropdown AND a bulk-apply target (the
 * action bar writes the choice straight into the queue's per-line
 * overrides, so multiple rows get their categories DURING the import
 * review — the user's 2026-12-24 ask). Source/Status are badge cells.
 *
 * §12.7zo: the Income source column — the user picks the deposit's source
 * (employer, client, person) from the transactions that have deposits;
 * the choice bulk-applies to the selected rows and rides the commit's
 * ``source_id`` (``/api/incomes/sources`` validates the id).
 */
function makePreviewColumns(
  overrides: Record<number, string>,
  categories: Category[],
  onOverride: (line: number, category: string) => void,
  sourceOverrides: Record<number, number | null>,
  sources: IncomeSource[],
  onSourceOverride: (line: number, sourceId: number | null) => void,
  /** §12.7zxh: the row-end Edit dialog's per-line leg overrides — the
   *  user's choice renders in the Leg column (override wins over the
   *  derived stamp), the same contract the Category column uses. */
  legOverrides: Record<number, "outflow" | "inflow" | "transfer" | null>,
): DataTableColumn<ImportPreviewRow>[] {
  const categoryNames = [...new Set(categories.map((c) => c.name))].sort();
  const sourceNames = [...sources].sort((left, right) =>
    left.name.localeCompare(right.name),
  ).map((source) => ({
    value: String(source.id),
    label: source.name,
  }));
  return [
    {
      id: "line",
      header: "Line",
      accessor: (row) => row.line,
      width: "sm",
    },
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
      id: "amount",
      header: "Amount",
      accessor: (row) => row.amount,
      cell: (row) => formatSignedMoney(row.amount),
      width: "sm",
    },
    {
      // §12.7zw-next: the Category cell shows the derived category with the
      // override winning; a ``new``/``fallback`` source is a SUGGESTION and
      // carries the amber "Suggested" marker (the same vocabulary the
      // processed grid uses).
      id: "category",
      header: "Category",
      accessor: (row) => overrides[row.line] ?? row.category ?? "",
      cell: (row) => {
        const overridden = overrides[row.line] !== undefined;
        const value = overridden ? overrides[row.line] : row.category;
        if (value === null || value === undefined || value === "") return "—";
        const suggested = !overridden &&
          (row.category_source === "new" || row.category_source === "fallback");
        return (
          <span className="inline-flex items-center gap-1">
            <span>{value}</span>
            {suggested && (
              <Badge variant={categorySourceBadgeVariant(row.category_source)}>
                Suggested
              </Badge>
            )}
          </span>
        );
      },
      edit: {
        kind: "select",
        options: [
          { value: "", label: "— suggested —" },
          ...categoryNames.map((name) => ({ value: name, label: name })),
        ],
        onCommit: (row, value) => {
          // "" clears the override back to the suggested category.
          onOverride(row.line, value);
        },
      },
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
        const id =
          row.line in sourceOverrides ? sourceOverrides[row.line] : row.source_id;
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
          // "" clears the choice back to unassigned.
          onSourceOverride(row.line, value === "" ? null : Number(value));
        },
      },
    },
    {
      id: "category_source",
      header: "Category source",
      width: "sm",
      cell: (row) => (
        <Badge variant={categorySourceBadgeVariant(row.category_source)}>
          {categorySourceLabel(row.category_source)}
        </Badge>
      ),
    },
    {
      // §12.7zs: the derive stage's tags — the preview shows the bucket +
      // transfer leg the commit will apply, before the user processes.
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
        // so the preview must show it too.
        const leg =
          row.line in legOverrides ? legOverrides[row.line] : row.leg;
        return isPairedLeg(leg) ? "Paired" : "Unpaired";
      },
      width: "sm",
      cell: (row) => {
        const leg = row.line in legOverrides ? legOverrides[row.line] : row.leg;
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
        const overridden = overrides[row.line] !== undefined;
        const status = rowStatus(row, overridden);
        // §12.7zzz: a READY row's staged-table fix prompts ride alongside
        // the Ready badge — the pipeline's flag map (each value IS the
        // human wording: "Unbound — pick or create an account", …).
        const flagEntries = Object.entries(row.flags ?? {});
        if (status === "ready" && flagEntries.length > 0) {
          return (
            <span
              className="inline-flex items-center gap-1"
              title={flagEntries.map(([, text]) => text).join("\n")}
            >
              <Badge variant={rowStatusBadgeVariant(status)}>
                {rowStatusLabel(status)}
              </Badge>
              <span className="truncate text-xs text-muted-foreground">
                {flagEntries.map(([key]) => key).join(" · ")}
              </span>
            </span>
          );
        }
        return <Badge variant={rowStatusBadgeVariant(status)}>{rowStatusLabel(status)}</Badge>;
      },
    },
  ];
}

export interface CsvImportItemProps {
  /** The queued CSV (account, preview, overrides and busy state live here). */
  item: CsvQueueItem;
  /** Existing categories for the mapping panel's create/map/override selects. */
  categories: Category[];
  /** Banking accounts for the commit-binding Select (S2). */
  accounts?: Account[];
  /** §12.7zo: income sources for the rows grid's Source override Select. */
  sources?: IncomeSource[];
  /** True while this item's preview, commit or decision is in flight. */
  busy?: boolean;
  /** Account-label edit (the dedupe fingerprint; pre-preview only). */
  onAccountChange: (account: string) => void;
  /** S2: account-row binding for the commit (null = leave unbound). */
  onAccountSelectionChange: (accountId: number | null) => void;
  /** Runs (or re-runs) the preview; a re-preview resets the overrides. */
  onPreview: () => void;
  /** Per-line category override from the mapping panel / needs-review selects. */
  onOverride: (line: number, category: string) => void;
  /** §12.7zo: per-line income-source override (null = unassigned). */
  onSourceOverride?: (line: number, sourceId: number | null) => void;
  /** Called with the created name after a successful create-category POST —
   *  the hub uses it to refetch its category list so the new category shows
   *  up in every override/mapping Select immediately. */
  onCategoryCreated?: (name: string) => void;
  /** Called with the created account after a successful create-account POST —
   *  the hub uses it to refetch the account list so the new account shows up
   *  in the bind Select and gets pre-selected. */
  onAccountCreated?: (account: Account) => void;
  /** §12.7zp: the Edit-Selected dialog's per-line account re-link (null =
   *  the request-level bind applies). */
  onAccountOverride?: (line: number, accountId: number | null) => void;
  /** §12.7zr: the Edit-Selected dialog's per-line transfer-leg override
   *  (the explicit leg wins the plan's auto-pair stamp). */
  onLegOverride?: (
    line: number,
    leg: "outflow" | "inflow" | "transfer" | null,
  ) => void;
  /** Commits the resolved rows via the parent's runner. */
  onCommit: () => void;
  /** §12.7zv: seed one accepted AI proposal from the processed stage — the
   *  parent POSTs the accept endpoint, refetches the category list when the
   *  accept created one, then re-processes so the plan reflects the new
   *  rule. The card's pre-process ask/accept flow retired into this
   *  post-process panel. */
  onAcceptSuggestion?: (suggestion: AiCategorySuggestion) => void;
  /** Removes the item from the queue (pre-commit only). */
  onRemove: () => void;
  /** Re-runs the failed preview/commit. */
  onRetry: () => void;
  /** §12.7zp: sends the reviewed rows to processing — the parent runs the
   *  dry-run POST and stores the plan on the item. */
  onProcess?: () => void;
}

/**
 * §12.2 hub: the preview/commit UI of one queued CSV — the body of the
 * deleted `BankImportCard` minus its file input and minus the merchant
 * rules card, fully controlled by the parent queue. The account feeds
 * `import_hash`, so it is editable until the first preview; after that an
 * account change routes through "Preview again" (the re-preview resets the
 * per-line overrides).
 */
export function CsvImportItem({
  item,
  categories,
  accounts = [],
  sources = [],
  busy = false,
  onAccountChange,
  onAccountSelectionChange,
  onPreview,
  onOverride,
  onSourceOverride,
  onCategoryCreated,
  onAccountCreated,
  onAccountOverride,
  onLegOverride,
  onCommit,
  onAcceptSuggestion,
  onRemove,
  onRetry,
  onProcess,
}: CsvImportItemProps) {
  // Local copy of the account for the typed Input; the parent owns the
  // canonical value. Before the first preview every keystroke routes to the
  // parent (it pre-fills the filename stem); once a preview exists the new
  // value only lands via "Preview again" (which resets the overrides).
  const [accountDraft, setAccountDraft] = useState(item.account);
  /** The create-account form's open state + draft (missing-account flow). */
  const [creatingAccount, setCreatingAccount] = useState(false);
  const [newAccountDraft, setNewAccountDraft] = useState<AccountDraft>(
    emptyAccountDraft(),
  );
  const preview = item.preview;
  const summary = preview ? importSummary(preview) : null;
  const pendingNewRows = preview ? newCategoryRows(preview) : [];
  const badRows = preview ? invalidRows(preview) : [];
  const commitRows = preview
    ? buildCommitRows(
        preview,
        item.overrides,
        item.sourceOverrides ?? {},
        item.legOverrides ?? {},
      )
    : [];
  const previewAgain =
    preview !== null && accountDraft.trim() !== item.account.trim();

  /**
   * The preview's account match (the D11 rule): the account the CSV's label
   * resolves to among the existing rows. ``undefined`` = no preview yet;
   * ``null`` = a preview exists but nothing matched (the missing-account
   * alert). Note: `?? undefined` would collapse the null into undefined —
   * the two states must stay distinct.
   */
  const matchedAccount = preview === null ? undefined : preview.account_match;

  /** The Bind Select's effective value: the user's selection wins; otherwise
   *  the preview match pre-selects; otherwise "unbound". */
  const bindValue =
    item.accountId !== null
      ? String(item.accountId)
      : matchedAccount !== undefined && matchedAccount !== null
        ? String(matchedAccount.id)
        : "unbound";
  /** The missing-account block shows when the preview exists but nothing
   *  matched AND the user has not explicitly chosen an account (null = the
   *  explicit "unbound" choice, which hides it). The create-account form
   *  lives INSIDE this block, so `creatingAccount` must NOT gate it. */
  const accountMissing =
    preview !== null &&
    matchedAccount === null &&
    item.accountId === null;

  /**
   * The account Input's change handler: pre-preview the parent adopts the
   * draft immediately; post-preview the draft waits for "Preview again".
   */
  function handleAccountChange(value: string) {
    setAccountDraft(value);
    if (preview === null) onAccountChange(value);
  }

  /**
   * Create the proposed category, then re-preview so the row resolves at the
   * exact-name "bank" step instead of proposing a new category. `name` is the
   * TYPED name from the mapping panel (pre-filled with the bank label);
   * `onCategoryCreated` lets the hub refetch the category list.
   */
  async function createCategory(name: string, isIncome: boolean) {
    await api.post<Category>("/api/tracker/categories", {
      name,
      description: "",
      is_income: isIncome,
    });
    toast.success(`Category "${name}" created`);
    onCategoryCreated?.(name);
    onPreview();
  }

  /**
   * Persist a bank-label → category alias, then re-preview (which resets the
   * per-row overrides): every future import of that label maps automatically.
   */
  async function mapAlias(bankCategory: string, category: string) {
    await api.post<ImportAliasesResponse>("/api/imports/aliases", {
      bank_category: bankCategory,
      category,
    });
    toast.success(`"${bankCategory}" now maps to ${category}`);
    onPreview();
  }

  /** §12.7y-next: the AI-suggest POSTs retired from the mapping panel into
   *  the processed stage (§12.7zv) — the process response carries the
   *  proposals and the accept endpoint seeds one; ``onAcceptSuggestion``
   *  relays the accept to the hub, which re-processes. */

  /**
   * Create a Banking account from the create-account form (the
   * missing-account flow), pre-select it for the bind, and let the hub
   * refresh its account list. The draft pre-fills from the CSV's account
   * label (the fingerprint the user typed) so a future export of the same
   * account matches by number.
   */
  async function createAccount() {
    const label = newAccountDraft.label.trim() || accountDraft.trim();
    if (newAccountDraft.institution.trim() === "" || label === "") return;
    const account = await api.post<Account>("/api/accounts", {
      institution: newAccountDraft.institution.trim(),
      kind: newAccountDraft.kind,
      account_number: newAccountDraft.account_number.trim(),
      label,
      display_name: newAccountDraft.display_name.trim(),
      is_asset: newAccountDraft.kind !== "credit_card",
    });
    toast.success(`Account "${accountDisplayName(account)}" created`);
    onAccountCreated?.(account);
    onAccountSelectionChange(account.id);
    setCreatingAccount(false);
    setNewAccountDraft(emptyAccountDraft());
  }

  function attemptCommit() {
    onCommit();
  }

  /** §12.7zw-next: the preview grid's row-end Edit button — the row whose
   *  full-context edit dialog is open (null = closed). */
  const [editingRow, setEditingRow] = useState<ImportPreviewRow | null>(null);

  /** §12.7zw-next: the row-end Edit dialog's Apply — routes the non-null
   *  choices through the parent's per-line override handlers. */
  function applyRowEdit(row: ImportPreviewRow, choice: PreviewRowEditChoice): void {
    if (choice.category !== null) onOverride(row.line, choice.category);
    if (choice.sourceId !== null) onSourceOverride?.(row.line, choice.sourceId);
    if (choice.accountId !== null) onAccountOverride?.(row.line, choice.accountId);
    if (choice.leg !== null) onLegOverride?.(row.line, choice.leg);
    setEditingRow(null);
  }

  /** The row-end Edit dialog's pre-selections: the row's OWN effective
   *  values (override > derived), mirroring the grid cells. */
  function rowEditSeed(row: ImportPreviewRow): PreviewRowEditChoice {
    const category =
      item.overrides[row.line] !== undefined
        ? item.overrides[row.line]
        : row.category;
    const sourceId =
      row.line in (item.sourceOverrides ?? {})
        ? item.sourceOverrides?.[row.line]
        : row.source_id;
    const accountId =
      row.line in (item.accountOverrides ?? {})
        ? item.accountOverrides?.[row.line]
        : item.accountId ?? preview?.account_match?.id ?? null;
    return {
      category: category ?? null,
      sourceId: sourceId ?? null,
      accountId: accountId ?? null,
      // §12.7zxh: the leg override wins over the derived stamp — the
      // dialog pre-fills the row's OWN effective value.
      leg:
        row.line in (item.legOverrides ?? {})
          ? item.legOverrides?.[row.line] ?? null
          : row.leg ?? null,
    };
  }

  /** §12.7zp: apply the Edit-Selected dialog's choice — the parent stores
   *  the per-line overrides, then re-runs the process POST (the plan
   *  refreshes with the re-linked rows). */
  function applyProcessedEdit(
    lines: number[],
    choice: {
      category: string | null;
      accountId: number | null;
      sourceId: number | null;
      leg: "outflow" | "inflow" | "transfer" | null;
    },
  ) {
    for (const line of lines) {
      if (choice.category !== null) onOverride(line, choice.category);
      if (choice.sourceId !== undefined)
        onSourceOverride?.(line, choice.sourceId);
      if (choice.accountId !== undefined)
        onAccountOverride?.(line, choice.accountId);
      // §12.7zr: the leg override rides the same path (null = keep each
      // row's own derived leg).
      if (choice.leg !== undefined) onLegOverride?.(line, choice.leg);
    }
  }

  const body = () => {
    if (item.status === "previewing" && preview === null) {
      return <LoadingState label="Parsing the CSV…" />;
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
            <Button type="button" variant="ghost" onClick={onRemove} disabled={busy}>
              <Trash2 className="size-3.5" />
              Remove
            </Button>
          </div>
        </div>
      );
    }
    if (preview === null) {
      return (
        <div className="space-y-3">
          <Field
            label="Account"
            htmlFor={`csv-account-${item.key}`}
            hint="Used to fingerprint rows for duplicate detection — use the same label for every export of the same account"
          >
            <Input
              id={`csv-account-${item.key}`}
              placeholder="Checking ····1234"
              value={accountDraft}
              onChange={(event) => handleAccountChange(event.target.value)}
              disabled={busy}
            />
          </Field>
          <div className="flex flex-wrap items-center gap-2">
            <Button type="button" onClick={onPreview} disabled={busy}>
              <Upload className="size-3.5" />
              Preview
            </Button>
            <Button type="button" variant="ghost" onClick={onRemove} disabled={busy}>
              <Trash2 className="size-3.5" />
              Remove
            </Button>
          </div>
        </div>
      );
    }

    return (
      <div className="space-y-5">
        <Field
          label="Account"
          htmlFor={`csv-account-${item.key}`}
          hint="Used to fingerprint rows for duplicate detection — use the same label for every export of the same account"
        >
          <Input
            id={`csv-account-${item.key}`}
            placeholder="Checking ····1234"
            value={accountDraft}
            onChange={(event) => handleAccountChange(event.target.value)}
            disabled={busy}
          />
        </Field>

        <Field
          label="Bind to account"
          htmlFor={`csv-bind-${item.key}`}
          hint={
            matchedAccount !== null && matchedAccount !== undefined
              ? `Matches the existing account "${accountDisplayName(matchedAccount)}" — change it only if these rows belong elsewhere`
              : "Optional: commit the rows against an existing Banking account — leave unbound to pair them later from Banking settings"
          }
        >
          <Select
            value={bindValue}
            onValueChange={(value) =>
              onAccountSelectionChange(value === "unbound" ? null : Number(value))
            }
            disabled={busy || accounts.length === 0}
          >
            <SelectTrigger
              id={`csv-bind-${item.key}`}
              className="w-full max-w-md"
              aria-label="Bind the committed rows to a Banking account"
            >
              <SelectValue placeholder="Unbound (pair later)" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="unbound">Unbound (pair later)</SelectItem>
              {accounts.map((account) => (
                <SelectItem key={account.id} value={String(account.id)}>
                  {accountDisplayName(account)}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </Field>

        {accountMissing && (
          <Alert variant="warning">
            <TriangleAlert className="size-4" />
            <AlertTitle>Account missing</AlertTitle>
            <AlertDescription className="space-y-3">
              <p>
                No Banking account matches "{item.account.trim() ||
                  "this file"}". Select an existing account above, or create
                a new one:
              </p>
              {creatingAccount ? (
                <AccountCreateForm
                  idPrefix={`csv-new-${item.key}`}
                  draft={newAccountDraft}
                  onChange={setNewAccountDraft}
                  onSubmit={() => void createAccount()}
                  onCancel={() => {
                    setCreatingAccount(false);
                    setNewAccountDraft(emptyAccountDraft());
                  }}
                  busy={busy}
                  labelHint="Defaults to the CSV's account label."
                />
              ) : (
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  onClick={() => {
                    const parsed = parseAccountLabel(item.account.trim());
                    setNewAccountDraft(
                      emptyAccountDraft({
                        institution: parsed?.institution ?? "",
                        kind: parsed?.kind ?? "credit_card",
                        account_number: parsed?.account_number ?? item.account.trim(),
                        label: parsed?.label ?? item.account.trim(),
                      }),
                    );
                    setCreatingAccount(true);
                  }}
                  disabled={busy}
                >
                  Create a new account
                </Button>
              )}
            </AlertDescription>
          </Alert>
        )}

        <div className="flex flex-wrap gap-2">
          <Badge variant="secondary">Total: {preview.total_rows}</Badge>
          {summary && (
            <>
              <Badge variant="outline">Ready: {summary.ready}</Badge>
              <Badge variant="outline">Duplicates: {summary.duplicates}</Badge>
              <Badge
                variant={summary.invalid > 0 ? "destructive" : "outline"}
              >
                Invalid: {summary.invalid}
              </Badge>
              {summary.newCategories > 0 && (
                <Badge variant="warning">New category: {summary.newCategories}</Badge>
              )}
              {summary.fallback > 0 && (
                <Badge variant="warning">Needs review: {summary.fallback}</Badge>
              )}
            </>
          )}
        </div>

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

        {item.processed !== null ? (
          <>
            <p className="text-sm text-muted-foreground">
              Processed review — the plan the commit will stamp. Apply the
              Edit Selected dialog's choice, then import.
            </p>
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
              categories={categories.map((category) => category.name)}
              sources={sources}
              onEdit={(lines, choice) => {
                applyProcessedEdit(lines, choice);
                onProcess?.();
              }}
              rowKeyOf={(row) => row.line}
            />
          </>
        ) : (
          <>
            <DataTable<ImportPreviewRow>
              data={preview.rows}
              columns={makePreviewColumns(
                item.overrides,
                categories,
                onOverride,
                item.sourceOverrides ?? {},
                sources,
                (line, sourceId) => onSourceOverride?.(line, sourceId),
                item.legOverrides ?? {},
              )}
              height={420}
              emptyMessage="No rows parsed from this file."
              editable
              onBulkApply={(rows, columnId, value) => {
                if (columnId === "category") {
                  for (const row of rows) onOverride(row.line, value);
                  return Promise.resolve();
                }
                if (columnId === "source") {
                  for (const row of rows)
                    onSourceOverride?.(row.line, value === "" ? null : Number(value));
                  return Promise.resolve();
                }
                return Promise.resolve();
              }}
              getRowId={(row) => String(row.line)}
              onRowEdit={setEditingRow}
            />

            <CategoryMappingPanel
              preview={preview}
              categories={categories}
              overrides={item.overrides}
              onOverride={onOverride}
              onCreateCategory={createCategory}
              onMapAlias={mapAlias}
              busy={busy}
            />
          </>
        )}

        {pendingNewRows.length > 0 && commitRows.length === 0 && (
          <p className="text-sm text-muted-foreground">
            {pendingNewRows.length} row(s) need a category decision (create the
            category, map the bank label, or override each row) before they can
            be imported.
          </p>
        )}

        {badRows.length > 0 && (
          <div className="space-y-2 rounded-lg border border-dashed p-3">
            <div className="flex items-center gap-2 text-sm font-medium">
              <TriangleAlert className="size-4" />
              Invalid rows ({badRows.length})
            </div>
            <ul className="space-y-1 text-sm text-muted-foreground">
              {badRows.map((row) => (
                <li key={row.line}>
                  Line {row.line}: {row.description || "(no description)"} —{" "}
                  {row.errors.join("; ")}
                </li>
              ))}
            </ul>
          </div>
        )}

        {item.status === "error" && (
          <Alert variant="destructive">
            <TriangleAlert className="size-4" />
            <AlertTitle>Import failed</AlertTitle>
            <AlertDescription>{item.error ?? "Unknown error."}</AlertDescription>
          </Alert>
        )}

        {item.commitResult !== null && (
          <p className="text-sm text-muted-foreground">
            Imported {item.commitResult.imported} transaction(s).
            {item.commitResult.skipped_duplicates > 0 &&
              ` Skipped ${item.commitResult.skipped_duplicates} duplicate(s).`}
            {item.commitResult.batch_id !== null &&
              ` (batch #${item.commitResult.batch_id})`}
          </p>
        )}

        <div className="flex flex-wrap items-center gap-2">
          {preview !== null && onProcess !== undefined && (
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
              table — the staged table's job is fixing the flags, the
              processed table's job is importing the plan. */}
          {item.processed !== null && (
            <Button
              type="button"
              onClick={attemptCommit}
              disabled={busy || commitRows.length === 0 || item.status === "committed"}
            >
              {item.status === "committing" ? (
                <RefreshCw className="size-3.5 animate-spin" />
              ) : (
                <Upload className="size-3.5" />
              )}
              {item.status === "committing"
                ? "Saving…"
                : `Import ${commitRows.length} transaction(s)`}
            </Button>
          )}
          {previewAgain && (
            <Button
              type="button"
              onClick={() => {
                onAccountChange(accountDraft.trim());
                onPreview();
              }}
              disabled={busy}
            >
              <RefreshCw className="size-3.5" />
              Preview again
            </Button>
          )}
          {item.status === "error" && (
            <Button type="button" onClick={onRetry} disabled={busy}>
              <RefreshCw className="size-3.5" />
              Retry
            </Button>
          )}
          {item.status !== "committed" && (
            <Button type="button" variant="ghost" onClick={onRemove} disabled={busy}>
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
            CSV · {queueStatusLabel(item.status)}
          </CardDescription>
        </div>
      </CardHeader>
      <CardContent className="space-y-4">
        {body()}
      </CardContent>
      {editingRow !== null && (
        <PreviewRowEditDialog
          title={`Edit row ${editingRow.line}`}
          subtitle={`${formatDate(editingRow.date)} · ${editingRow.description} · ${formatSignedMoney(editingRow.amount)}`}
          initial={rowEditSeed(editingRow)}
          categories={[...new Set(categories.map((category) => category.name))].sort()}
          accounts={accounts}
          sources={sources}
          onApply={(choice) => applyRowEdit(editingRow, choice)}
          onCancel={() => setEditingRow(null)}
        />
      )}
    </Card>
  );
}