import { useRef, useState, type ChangeEvent, type FormEvent } from "react";
import type { ColDef, ICellRendererParams } from "ag-grid-community";
import {
  ListPlus,
  Plus,
  RefreshCw,
  Trash2,
  TriangleAlert,
  Upload,
} from "lucide-react";
import { toast } from "sonner";

import { EmptyState, ErrorState, LoadingState } from "@/components/common/States";
import { DataGrid } from "@/components/grid/DataGrid";
import {
  dateFormatter,
  signedMoneyFormatter,
  textFormatter,
} from "@/components/grid/renderers";
import { Field } from "@/components/forms/Field";
import { CategoryMappingPanel } from "@/components/imports/CategoryMappingPanel";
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
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { api } from "@/lib/api";
import {
  buildCommitRows,
  categorySourceBadgeVariant,
  categorySourceLabel,
  importSummary,
  invalidRows,
  newCategoryRows,
  rowStatus,
  rowStatusLabel,
  rowStatusBadgeVariant,
} from "@/lib/imports";
import { isIntegerInRange, safeErrorMessage } from "@/lib/format";
import { useAsyncData } from "@/lib/hooks";
import { cn } from "@/lib/utils";
import type {
  Category,
  ImportAliasesResponse,
  ImportCommitResult,
  ImportCommitRow,
  ImportPreview,
  ImportPreviewRow,
  MerchantRule,
} from "@/types";

/** Largest accepted CSV size in characters (about 2 MB of text). */
const MAX_CSV_CHARS = 2_000_000;

function makePreviewColumnDefs(overrides: Record<number, string>): ColDef<ImportPreviewRow>[] {
  return [
    {
      field: "line",
      headerName: "Line",
      maxWidth: 90,
      valueFormatter: (params) =>
        typeof params.value === "number" ? String(params.value) : "—",
    },
    { field: "date", headerName: "Date", maxWidth: 130, valueFormatter: dateFormatter },
    { field: "description", headerName: "Description", minWidth: 180 },
    { field: "amount", headerName: "Amount", maxWidth: 140, valueFormatter: signedMoneyFormatter },
    {
      field: "category",
      headerName: "Category",
      valueFormatter: textFormatter,
    },
    {
      colId: "category_source",
      headerName: "Source",
      maxWidth: 120,
      sortable: false,
      filter: false,
      cellRenderer: (params: ICellRendererParams<ImportPreviewRow>) =>
        params.data ? (
          <Badge variant={categorySourceBadgeVariant(params.data.category_source)}>
            {categorySourceLabel(params.data.category_source)}
          </Badge>
        ) : null,
    },
    {
      colId: "status",
      headerName: "Status",
      maxWidth: 140,
      sortable: false,
      filter: false,
      cellRenderer: (params: ICellRendererParams<ImportPreviewRow>) => {
        if (!params.data) return null;
        const overridden = overrides[params.data.line] !== undefined;
        const status = rowStatus(params.data, overridden);
        return <Badge variant={rowStatusBadgeVariant(status)}>{rowStatusLabel(status)}</Badge>;
      },
    },
  ];
}

export function BankImportCard({
  categories,
  onImported,
  onAliasChanged,
}: {
  categories: Category[];
  /** Called after a successful commit (the history card refreshes on it). */
  onImported?: () => void;
  /** Called after a bank-label alias is saved (the aliases card reloads). */
  onAliasChanged?: () => void;
}) {
  const [csvText, setCsvText] = useState<string | null>(null);
  const [filename, setFilename] = useState<string | null>(null);
  const [account, setAccount] = useState("");
  const [preview, setPreview] = useState<ImportPreview | null>(null);
  const [overrides, setOverrides] = useState<Record<number, string>>({});
  const [fileError, setFileError] = useState<string | null>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [commitError, setCommitError] = useState<string | null>(null);
  const [previewBusy, setPreviewBusy] = useState(false);
  const [commitBusy, setCommitBusy] = useState(false);
  const [decisionBusy, setDecisionBusy] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);

  function resetFileState() {
    setCsvText(null);
    setFilename(null);
    setPreview(null);
    setOverrides({});
    setFileError(null);
    setPreviewError(null);
    setCommitError(null);
    if (fileInputRef.current) fileInputRef.current.value = "";
  }

  async function handleFileChange(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    if (!file) {
      resetFileState();
      return;
    }
    setFileError(null);
    setPreviewError(null);
    setCommitError(null);
    setPreview(null);
    setOverrides({});
    try {
      const text = await file.text();
      if (text.length > MAX_CSV_CHARS) {
        setFileError(
          `File is too large (${text.length.toLocaleString("en-US")} characters; limit ${MAX_CSV_CHARS.toLocaleString("en-US")}).`,
        );
        setCsvText(null);
        setFilename(null);
        if (fileInputRef.current) fileInputRef.current.value = "";
        return;
      }
      setCsvText(text);
      setFilename(file.name);
    } catch (err) {
      setFileError(safeErrorMessage(err));
      setCsvText(null);
      setFilename(null);
    }
  }

  async function handlePreview() {
    if (csvText === null) return;
    setPreviewBusy(true);
    setPreviewError(null);
    setCommitError(null);
    try {
      const result = await api.post<ImportPreview>("/api/imports/preview", {
        csv_text: csvText,
        account: account.trim(),
      });
      setPreview(result);
      setOverrides({});
    } catch (err) {
      setPreviewError(safeErrorMessage(err));
      setPreview(null);
      setOverrides({});
    } finally {
      setPreviewBusy(false);
    }
  }

  async function handleCommit(rows: ImportCommitRow[]) {
    setCommitBusy(true);
    setCommitError(null);
    try {
      const result = await api.post<ImportCommitResult>(
        "/api/imports/commit",
        {
          account: account.trim(),
          filename: filename ?? "",
          rows,
        },
      );
      const parts = [`Imported ${result.imported} transaction(s).`];
      if (result.skipped_duplicates > 0) {
        parts.push(`Skipped ${result.skipped_duplicates} duplicate(s).`);
      }
      toast.success(parts.join(" "));
      resetFileState();
      onImported?.();
    } catch (err) {
      setCommitError(safeErrorMessage(err));
    } finally {
      setCommitBusy(false);
    }
  }

  /** Re-preview the loaded CSV so the mapping panel re-resolves categories. */
  async function rePreview() {
    if (csvText === null) return;
    setPreviewBusy(true);
    setPreviewError(null);
    try {
      const result = await api.post<ImportPreview>("/api/imports/preview", {
        csv_text: csvText,
        account: account.trim(),
      });
      setPreview(result);
      setOverrides({});
    } catch (err) {
      setPreviewError(safeErrorMessage(err));
    } finally {
      setPreviewBusy(false);
    }
  }

  /**
   * Create the proposed category, then re-preview: the row now resolves at
   * the exact-name "bank" step instead of proposing a new category.
   */
  async function handleCreateCategory(name: string, isIncome: boolean) {
    setDecisionBusy(true);
    setCommitError(null);
    try {
      await api.post<Category>("/api/tracker/categories", {
        name,
        description: "",
        is_income: isIncome,
      });
      toast.success(`Category "${name}" created`);
      await rePreview();
    } finally {
      setDecisionBusy(false);
    }
  }

  /**
   * Persist a bank-label → category alias, then re-preview (which resets the
   * per-row overrides): every future import of that label maps automatically.
   */
  async function handleMapAlias(bankCategory: string, category: string) {
    setDecisionBusy(true);
    setCommitError(null);
    try {
      await api.post<ImportAliasesResponse>("/api/imports/aliases", {
        bank_category: bankCategory,
        category,
      });
      toast.success(`"${bankCategory}" now maps to ${category}`);
      onAliasChanged?.();
      await rePreview();
    } finally {
      setDecisionBusy(false);
    }
  }

  const summary = preview ? importSummary(preview) : null;
  const pendingNewRows = preview ? newCategoryRows(preview) : [];
  const badRows = preview ? invalidRows(preview) : [];
  const commitRows = preview ? buildCommitRows(preview, overrides) : [];
  const busy = previewBusy || commitBusy || decisionBusy;

  return (
    <div className="space-y-6">
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Upload className="size-4" />
            Import bank statement (CSV)
          </CardTitle>
          <CardDescription>
            Upload a CSV to preview it, review the parsed rows and categories,
            then commit them as ledger transactions. Rows are matched to
            categories by the bank's own category first, then merchant rules,
            then a sign-based fallback that you can confirm below.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-5">
          <div className="grid gap-4 sm:grid-cols-2">
            <Field
              label="CSV file"
              htmlFor="bank-import-file"
              hint="Comma-separated with a header row (max 2,000,000 characters)"
            >
              <Input
                ref={fileInputRef}
                id="bank-import-file"
                type="file"
                accept=".csv,text/csv"
                onChange={(event) => void handleFileChange(event)}
                disabled={busy}
              />
            </Field>
            <Field
              label="Account (optional)"
              htmlFor="bank-import-account"
              hint="Only used to fingerprint rows for duplicate detection"
            >
              <Input
                id="bank-import-account"
                placeholder="Checking ····1234"
                value={account}
                onChange={(event) => setAccount(event.target.value)}
                disabled={busy}
              />
            </Field>
          </div>

          {fileError && (
            <Alert variant="destructive">
              <TriangleAlert className="size-4" />
              <AlertTitle>Could not read the file</AlertTitle>
              <AlertDescription>{fileError}</AlertDescription>
            </Alert>
          )}

          <div className="flex flex-wrap items-center gap-2">
            <Button
              type="button"
              onClick={() => void handlePreview()}
              disabled={csvText === null || busy}
            >
              {previewBusy ? (
                <RefreshCw className="size-3.5 animate-spin" />
              ) : (
                <Upload className="size-3.5" />
              )}
              {previewBusy ? "Previewing…" : "Preview"}
            </Button>
            {csvText !== null && (
              <span className="text-sm text-muted-foreground">
                Loaded {filename ?? "file"}
              </span>
            )}
          </div>

          {previewError && (
            <Alert variant="destructive">
              <TriangleAlert className="size-4" />
              <AlertTitle>Preview failed</AlertTitle>
              <AlertDescription>{previewError}</AlertDescription>
            </Alert>
          )}

          {preview && summary && (
            <div className="space-y-5">
              <div className="flex flex-wrap gap-2">
                <Badge variant="secondary">Total: {preview.total_rows}</Badge>
                <Badge variant="outline">Ready: {summary.ready}</Badge>
                <Badge variant="outline">Duplicates: {summary.duplicates}</Badge>
                <Badge variant={summary.invalid > 0 ? "destructive" : "outline"}>
                  Invalid: {summary.invalid}
                </Badge>
                {summary.newCategories > 0 && (
                  <Badge variant="warning">
                    New category: {summary.newCategories}
                  </Badge>
                )}
                {summary.fallback > 0 && (
                  <Badge variant="warning">Needs review: {summary.fallback}</Badge>
                )}
              </div>

              {preview.warnings.length > 0 && (
                <Alert variant="warning">
                  <TriangleAlert className="size-4" />
                  <AlertTitle>Preview warnings</AlertTitle>
                  <AlertDescription>
                    <ul className="list-disc space-y-1 pl-4">
                      {preview.warnings.map((warning) => (
                        <li key={warning}>{warning}</li>
                      ))}
                    </ul>
                  </AlertDescription>
                </Alert>
              )}

              <DataGrid<ImportPreviewRow>
                rowData={preview.rows}
                columnDefs={makePreviewColumnDefs(overrides)}
                height={320}
                emptyMessage="No rows parsed from this file."
                getRowId={({ data: row }) => String(row.line)}
              />

              <CategoryMappingPanel
                preview={preview}
                categories={categories}
                overrides={overrides}
                onOverride={(line, category) =>
                  setOverrides((prev) => ({ ...prev, [line]: category }))
                }
                onCreateCategory={(name, isIncome) =>
                  handleCreateCategory(name, isIncome)
                }
                onMapAlias={(bankCategory, category) =>
                  handleMapAlias(bankCategory, category)
                }
                busy={busy}
              />

              {pendingNewRows.length > 0 && commitRows.length === 0 && (
                <p className="text-sm text-muted-foreground">
                  {pendingNewRows.length} row(s) need a category decision
                  (create the category, map the bank label, or override each
                  row) before they can be imported.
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

              {commitError && (
                <Alert variant="destructive">
                  <TriangleAlert className="size-4" />
                  <AlertTitle>Import failed</AlertTitle>
                  <AlertDescription>{commitError}</AlertDescription>
                </Alert>
              )}

              <div className="flex flex-wrap items-center gap-2">
                <Button
                  type="button"
                  onClick={() => void handleCommit(commitRows)}
                  disabled={commitRows.length === 0 || busy}
                >
                  {commitBusy ? (
                    <RefreshCw className="size-3.5 animate-spin" />
                  ) : (
                    <Upload className="size-3.5" />
                  )}
                  {commitBusy
                    ? "Importing…"
                    : `Import ${commitRows.length} transaction(s)`}
                </Button>
                <Button
                  type="button"
                  variant="ghost"
                  onClick={resetFileState}
                  disabled={busy}
                >
                  Clear
                </Button>
              </div>
            </div>
          )}
        </CardContent>
      </Card>

      <MerchantRulesCard categories={categories} />
    </div>
  );
}

function MerchantRulesCard({ categories }: { categories: Category[] }) {
  const rules = useAsyncData(() => api.get<MerchantRule[]>("/api/imports/rules"), []);
  const [pattern, setPattern] = useState("");
  const [category, setCategory] = useState("");
  const [priority, setPriority] = useState("0");
  const [addError, setAddError] = useState<string | null>(null);
  const [addBusy, setAddBusy] = useState(false);
  const [deleteBusyIds, setDeleteBusyIds] = useState<number[]>([]);
  const [deleteError, setDeleteError] = useState<string | null>(null);

  const categoryNames = categories.map((c) => c.name);

  async function addRule(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const trimmedPattern = pattern.trim();
    if (!trimmedPattern) {
      setAddError("Pattern is required.");
      return;
    }
    if (!category) {
      setAddError("Select a category.");
      return;
    }
    if (!isIntegerInRange(priority, -1000, 1000)) {
      setAddError("Priority must be a whole number between -1000 and 1000.");
      return;
    }
    setAddBusy(true);
    setAddError(null);
    try {
      await api.post<MerchantRule>("/api/imports/rules", {
        pattern: trimmedPattern,
        category,
        priority: Number.parseInt(priority, 10),
      });
      toast.success(`Merchant rule for "${trimmedPattern}" added`);
      setPattern("");
      rules.reload();
    } catch (err) {
      setAddError(safeErrorMessage(err));
    } finally {
      setAddBusy(false);
    }
  }

  async function deleteRule(id: number) {
    setDeleteBusyIds((prev) => [...prev, id]);
    setDeleteError(null);
    try {
      await api.delete<{ deleted: boolean }>(`/api/imports/rules/${id}`);
      toast.success("Merchant rule deleted");
      rules.reload();
    } catch (err) {
      setDeleteError(safeErrorMessage(err));
    } finally {
      setDeleteBusyIds((prev) => prev.filter((itemId) => itemId !== id));
    }
  }

  const ruleList = rules.data ?? [];

  return (
    <Card>
      <CardHeader className="flex-row items-start justify-between gap-3">
        <div className="space-y-1">
          <CardTitle className="flex items-center gap-2">
            <ListPlus className="size-4" />
            Merchant rules
          </CardTitle>
          <CardDescription>
            Map merchant description patterns to categories when the bank
            provides no category. Higher priority wins; patterns are matched
            case-insensitively as substrings.
          </CardDescription>
        </div>
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={rules.reload}
          disabled={rules.loading}
        >
          <RefreshCw className={cn("size-3.5", rules.loading && "animate-spin")} />
          Refresh
        </Button>
      </CardHeader>
      <CardContent className="space-y-5">
        {rules.loading && !rules.data && (
          <LoadingState label="Loading merchant rules…" />
        )}
        {rules.error && !rules.data && (
          <ErrorState message={rules.error} onRetry={rules.reload} />
        )}

        {!rules.loading && rules.data && ruleList.length === 0 && (
          <EmptyState
            title="No merchant rules yet"
            description="Add a rule below so repeated merchants map to the right category during CSV imports."
          />
        )}

        {ruleList.length > 0 && (
          <ul className="space-y-2">
            {ruleList.map((rule) => (
              <li
                key={rule.id}
                className="flex flex-wrap items-center justify-between gap-2 rounded-lg border bg-muted/30 p-2"
              >
                <div className="min-w-0 space-y-0.5">
                  <p className="truncate font-mono text-sm">{rule.pattern}</p>
                  <p className="text-xs text-muted-foreground">
                    → {rule.category} · priority {rule.priority}
                  </p>
                </div>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  className="text-destructive hover:text-destructive"
                  onClick={() => void deleteRule(rule.id)}
                  disabled={deleteBusyIds.includes(rule.id)}
                >
                  <Trash2 className="size-3.5" />
                  {deleteBusyIds.includes(rule.id) ? "Deleting…" : "Delete"}
                </Button>
              </li>
            ))}
          </ul>
        )}

        {deleteError && (
          <Alert variant="destructive">
            <TriangleAlert className="size-4" />
            <AlertTitle>Could not delete rule</AlertTitle>
            <AlertDescription>{deleteError}</AlertDescription>
          </Alert>
        )}

        <form
          onSubmit={(event) => void addRule(event)}
          className="space-y-3 rounded-lg border border-dashed p-3"
        >
          <div className="flex items-center gap-2 text-sm font-medium">
            <Plus className="size-4" />
            Add merchant rule
          </div>
          {addError && (
            <Alert variant="destructive">
              <TriangleAlert className="size-4" />
              <AlertTitle>Could not add rule</AlertTitle>
              <AlertDescription>{addError}</AlertDescription>
            </Alert>
          )}
          <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-4">
            <Field label="Pattern" htmlFor="merchant-rule-pattern">
              <Input
                id="merchant-rule-pattern"
                placeholder="trader joe's"
                value={pattern}
                onChange={(event) => setPattern(event.target.value)}
                disabled={addBusy}
              />
            </Field>
            <Field label="Category" htmlFor="merchant-rule-category">
              <Select
                value={category}
                onValueChange={setCategory}
                disabled={addBusy || categoryNames.length === 0}
              >
                <SelectTrigger id="merchant-rule-category">
                  <SelectValue placeholder="Category" />
                </SelectTrigger>
                <SelectContent>
                  {categoryNames.map((name) => (
                    <SelectItem key={name} value={name}>
                      {name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </Field>
            <Field
              label="Priority"
              htmlFor="merchant-rule-priority"
              hint="-1000 to 1000; higher wins"
            >
              <Input
                id="merchant-rule-priority"
                inputMode="numeric"
                value={priority}
                onChange={(event) => setPriority(event.target.value)}
                disabled={addBusy}
              />
            </Field>
            <div className="flex items-end">
              <Button
                type="submit"
                size="sm"
                disabled={addBusy || categoryNames.length === 0}
              >
                <Plus className="size-3.5" />
                {addBusy ? "Adding…" : "Add rule"}
              </Button>
            </div>
          </div>
        </form>
      </CardContent>
    </Card>
  );
}