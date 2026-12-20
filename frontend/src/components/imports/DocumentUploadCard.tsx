import { useRef, useState, type ChangeEvent } from "react";
import type { ColDef, ICellRendererParams } from "ag-grid-community";
import {
  CalendarDays,
  Eye,
  EyeOff,
  FileText,
  Home,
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
import { api } from "@/lib/api";
import {
  bankRows,
  commitFieldsFor,
  describeCommit,
  editableFieldsFor,
  editableKeysFor,
  fileToBase64,
  kindLabel,
  maskTin,
  MAX_DOCUMENT_TEXT_CHARS,
  MAX_UPLOAD_BYTES,
  mortgageScheduleSeed,
  mortgageSummaryRows,
} from "@/lib/documents";
import type { BankRow } from "@/lib/documents";
import { formatDateTime, formatPercent, safeErrorMessage } from "@/lib/format";
import { useAsyncData } from "@/lib/hooks";
import { cn } from "@/lib/utils";
import type {
  DocumentCommitResult,
  DocumentImport,
  DocumentKind,
  DocumentPreview,
  MortgageStatement,
  MortgageSuggestion,
  RecurringEntry,
} from "@/types";

/** A loaded file ready for preview/commit: text or base64 per content type. */
interface LoadedFile {
  filename: string;
  contentType: string;
  /** Present for non-PDF uploads (read with file.text()). */
  text: string | null;
  /** Present for PDF uploads (base64 of the raw bytes). */
  rawBase64: string | null;
}

function isPdf(file: File): boolean {
  return (
    file.type === "application/pdf" || file.name.toLowerCase().endsWith(".pdf")
  );
}

/**
 * Bank-statement preview columns: date/description/amount plus a Status
 * column rendering the preview's per-row duplicate/error flags (the same
 * imports-bridge status the CSV importer's grid shows). Errors win over
 * duplicates; a clean row renders an outline "Ready" badge.
 */
function bankRowStatus(row: BankRow): "ready" | "duplicate" | "error" {
  if (row.errors.length > 0) return "error";
  if (row.duplicate) return "duplicate";
  return "ready";
}

function makeBankPreviewColumnDefs(): ColDef<BankRow>[] {
  return [
    { field: "date", headerName: "Date", maxWidth: 130, valueFormatter: dateFormatter },
    { field: "description", headerName: "Description", minWidth: 180, valueFormatter: textFormatter },
    {
      field: "amount",
      headerName: "Amount",
      maxWidth: 140,
      valueFormatter: signedMoneyFormatter,
    },
    {
      colId: "status",
      headerName: "Status",
      maxWidth: 150,
      sortable: false,
      filter: false,
      cellRenderer: (params: ICellRendererParams<BankRow>) => {
        if (!params.data) return null;
        const status = bankRowStatus(params.data);
        if (status === "error") {
          const errors = params.data.errors;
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
        return <Badge variant="outline">Ready</Badge>;
      },
    },
  ];
}

/**
 * Read one upload into either ``text`` (non-PDF, via file.text()) or
 * ``rawBase64`` (PDF, via FileReader), enforcing the same client-side caps
 * as the backend: 10 MB raw / 400,000 characters of text.
 */
async function readDocumentFile(file: File): Promise<LoadedFile> {
  if (file.size > MAX_UPLOAD_BYTES) {
    throw new Error(
      `File is too large (${(file.size / (1024 * 1024)).toFixed(1)} MB; limit ${MAX_UPLOAD_BYTES / (1024 * 1024)} MB).`,
    );
  }
  if (isPdf(file)) {
    const rawBase64 = await fileToBase64(file);
    return {
      filename: file.name,
      contentType: "application/pdf",
      text: null,
      rawBase64,
    };
  }
  const text = await file.text();
  if (text.length > MAX_DOCUMENT_TEXT_CHARS) {
    throw new Error(
      `File is too large (${text.length.toLocaleString("en-US")} characters; limit ${MAX_DOCUMENT_TEXT_CHARS.toLocaleString("en-US")}).`,
    );
  }
  return {
    filename: file.name,
    contentType: file.type || "text/plain",
    text,
    rawBase64: null,
  };
}

interface DocumentUploadCardProps {
  title: string;
  description: string;
  /** Forced kind — the upload card always knows its document type. */
  kind: DocumentKind;
  /** File-input accept attribute, e.g. ".pdf,text/plain,.txt". */
  accept?: string;
  /** Refresh sibling cards (history/summary) after a successful commit. */
  onCommitted?: () => void;
}

/**
 * §11.5b: mask a TIN/EIN with a reveal toggle. Display-only — the stored
 * value is untouched; the toggle resets with the card's file state.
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
 * Generic §8.2 document upload card: file → preview (warnings, duplicate
 * badge, field summary) → commit. Mirrors the BankImportCard states and
 * toasts; money is decimal strings end to end, formatted only at display.
 *
 * §11.5a: the preview's field list is an editable form — every scalar field
 * (and the bank statement's account name) can be corrected before commit;
 * the commit posts the edited ``fields`` object and the backend skips the
 * LLM extraction for it.
 */
export function DocumentUploadCard({
  title,
  description,
  kind,
  accept = ".pdf,text/plain,.txt",
  onCommitted,
}: DocumentUploadCardProps) {
  const [loaded, setLoaded] = useState<LoadedFile | null>(null);
  const [preview, setPreview] = useState<DocumentPreview | null>(null);
  const [fileError, setFileError] = useState<string | null>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [commitError, setCommitError] = useState<string | null>(null);
  const [previewBusy, setPreviewBusy] = useState(false);
  const [commitBusy, setCommitBusy] = useState(false);
  /** §11.5a: the editable fields form state (raw strings, one per key). */
  const [editedFields, setEditedFields] = useState<Record<string, string>>({});
  /** §11.5b: whether the TIN/EIN row is revealed. */
  const [tinRevealed, setTinRevealed] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const busy = previewBusy || commitBusy;

  function resetFileState() {
    setLoaded(null);
    setPreview(null);
    setFileError(null);
    setPreviewError(null);
    setCommitError(null);
    setEditedFields({});
    setTinRevealed(false);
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
    setEditedFields({});
    setTinRevealed(false);
    try {
      setLoaded(await readDocumentFile(file));
    } catch (err) {
      setFileError(safeErrorMessage(err));
      setLoaded(null);
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  }

  function previewBody(): Record<string, unknown> {
    if (!loaded) return {};
    const body: Record<string, unknown> = {
      filename: loaded.filename,
      content_type: loaded.contentType,
    };
    if (loaded.text !== null) body["text"] = loaded.text;
    if (loaded.rawBase64 !== null) body["raw_base64"] = loaded.rawBase64;
    return body;
  }

  async function handlePreview() {
    if (loaded === null) return;
    setPreviewBusy(true);
    setPreviewError(null);
    setCommitError(null);
    try {
      const result = await api.post<DocumentPreview>("/api/documents/preview", {
        ...previewBody(),
        kind,
      });
      setPreview(result);
      setEditedFields(editableFieldsFor(kind, result.fields));
      setTinRevealed(false);
    } catch (err) {
      setPreviewError(safeErrorMessage(err));
      setPreview(null);
    } finally {
      setPreviewBusy(false);
    }
  }

  async function handleCommit() {
    if (loaded === null) return;
    setCommitBusy(true);
    setCommitError(null);
    try {
      const edited = commitFieldsFor(kind, editedFields);
      if (edited === null) {
        setCommitError(
          "Fix the highlighted fields before committing — every value " +
            "must be a number, a decimal, or empty.",
        );
        return;
      }
      const result = await api.post<DocumentCommitResult>("/api/documents/commit", {
        ...previewBody(),
        kind,
        fields: edited,
      });
      toast.success(describeCommit(kind, result));
      resetFileState();
      onCommitted?.();
    } catch (err) {
      setCommitError(safeErrorMessage(err));
    } finally {
      setCommitBusy(false);
    }
  }

  /** Label for one editable key, reusing the display-row labels where
   * they exist so the form and the old read-only list never drift. */
  const FIELD_LABELS: Record<string, string> = {
    employer: "Employer",
    ein: "EIN",
    tax_year: "Tax year",
    state: "State",
    box1_wages: "Box 1 Wages",
    box2_federal_withheld: "Box 2 Federal withheld",
    box3_ss_wages: "Box 3 SS wages",
    box4_ss_tax: "Box 4 SS tax",
    box5_medicare_wages: "Box 5 Medicare wages",
    box6_medicare_tax: "Box 6 Medicare tax",
    box16_state_wages: "Box 16 State wages",
    box17_state_tax: "State tax (Box 17)",
    form: "Form",
    payer: "Payer",
    tin: "TIN",
    interest_income: "Interest income",
    federal_withheld: "Federal tax withheld",
    ordinary_dividends: "Ordinary dividends",
    qualified_dividends: "Qualified dividends",
    lender: "Lender",
    loan_number: "Loan number",
    statement_date: "Statement date",
    due_day: "Due day",
    total_payment: "Total payment",
    principal: "Principal",
    interest: "Interest",
    escrow: "Escrow",
    remaining_balance: "Remaining balance",
    interest_rate_percent: "Interest rate",
    account: "Account",
  };

  const editInvalid =
    preview !== null && commitFieldsFor(kind, editedFields) === null;
  const bankRowsList =
    preview !== null && kind === "bank_statement" ? bankRows(preview.fields) : [];

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <Upload className="size-4" />
          {title}
        </CardTitle>
        <CardDescription>{description}</CardDescription>
      </CardHeader>
      <CardContent className="space-y-5">
        <Field
          label={`${kindLabel(kind)} file`}
          htmlFor={`document-upload-${kind}`}
          hint={`PDF or text (max ${MAX_UPLOAD_BYTES / (1024 * 1024)} MB raw / ${MAX_DOCUMENT_TEXT_CHARS.toLocaleString("en-US")} characters)`}
        >
          <Input
            ref={fileInputRef}
            id={`document-upload-${kind}`}
            type="file"
            accept={accept}
            onChange={(event) => void handleFileChange(event)}
            disabled={busy}
          />
        </Field>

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
            disabled={loaded === null || busy}
          >
            {previewBusy ? (
              <RefreshCw className="size-3.5 animate-spin" />
            ) : (
              <Upload className="size-3.5" />
            )}
            {previewBusy ? "Previewing…" : "Preview"}
          </Button>
          {loaded !== null && (
            <span className="text-sm text-muted-foreground">
              Loaded {loaded.filename}
            </span>
          )}
        </div>

        {previewBusy && <LoadingState label="Previewing the document…" />}

        {previewError && (
          <Alert variant="destructive">
            <TriangleAlert className="size-4" />
            <AlertTitle>Preview failed</AlertTitle>
            <AlertDescription>{previewError}</AlertDescription>
          </Alert>
        )}

        {preview !== null && (
          <div className="space-y-5">
            <div className="flex flex-wrap gap-2">
              <Badge variant="outline">
                {kindLabel(preview.kind)} · {preview.filename}
              </Badge>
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

            {kind === "bank_statement" ? (
              <div className="space-y-3">
                <div className="grid gap-x-6 gap-y-1.5 rounded-lg border bg-muted/30 p-3 text-sm sm:grid-cols-2">
                  <div className="flex items-center justify-between gap-3">
                    <Label htmlFor="doc-account" className="text-muted-foreground">
                      Account
                    </Label>
                    <Input
                      id="doc-account"
                      className="h-8 w-56 text-right"
                      value={editedFields["account"] ?? ""}
                      onChange={(event) =>
                        setEditedFields((prev) => ({
                          ...prev,
                          account: event.target.value,
                        }))
                      }
                    />
                  </div>
                </div>
                <DataGrid<BankRow>
                  rowData={bankRowsList}
                  columnDefs={makeBankPreviewColumnDefs()}
                  height={320}
                  emptyMessage="No transaction rows were found in this statement."
                  getRowId={({ data: _row }, rowIndex) => String(rowIndex ?? 0)}
                />
              </div>
            ) : (
              <form
                className="grid gap-x-6 gap-y-2 rounded-lg border bg-muted/30 p-3 text-sm sm:grid-cols-2"
                onSubmit={(event) => {
                  event.preventDefault();
                  void handleCommit();
                }}
              >
                {editableKeysFor(kind).map((key) => {
                  const label = FIELD_LABELS[key] ?? key;
                  const inputId = `doc-field-${kind}-${key}`;
                  const isTin = key === "ein" || key === "tin";
                  const value = editedFields[key] ?? "";
                  return (
                    <div key={key} className="flex items-center justify-between gap-3">
                      <Label htmlFor={inputId} className="text-muted-foreground">
                        {label}
                      </Label>
                      {isTin ? (
                        <MaskedTin
                          label={label}
                          value={value}
                          revealed={tinRevealed}
                          onToggle={() => setTinRevealed((prev) => !prev)}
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
                            setEditedFields((prev) => ({
                              ...prev,
                              [key]: event.target.value,
                            }))
                          }
                        />
                      )}
                    </div>
                  );
                })}
                {editInvalid && (
                  <p className="sm:col-span-2 text-xs text-destructive">
                    One or more values are not valid — numbers and decimals
                    only (e.g. 85000.00); empty clears the field.
                  </p>
                )}
              </form>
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
                onClick={() => void handleCommit()}
                disabled={busy}
              >
                {commitBusy ? (
                  <RefreshCw className="size-3.5 animate-spin" />
                ) : (
                  <Upload className="size-3.5" />
                )}
                {commitBusy ? "Saving…" : "Commit"}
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
  );
}

/**
 * Tax-document upload history (audit rows filtered client-side to the
 * tax kinds "w2" and "tax_1099") with per-row delete. Reload after commits
 * via the returned refresh function — see the parent's `onCommitted` wiring.
 */
export function TaxDocumentsHistoryCard() {
  const history = useAsyncData(
    () => api.get<DocumentImport[]>("/api/documents"),
    [],
  );
  const [deleteBusyIds, setDeleteBusyIds] = useState<number[]>([]);
  const [deleteError, setDeleteError] = useState<string | null>(null);

  async function deleteDocument(id: number) {
    setDeleteBusyIds((prev) => [...prev, id]);
    setDeleteError(null);
    try {
      await api.delete<{ deleted: boolean }>(`/api/documents/${id}`);
      toast.success("Tax document import deleted from history");
      history.reload();
    } catch (err) {
      setDeleteError(safeErrorMessage(err));
    } finally {
      setDeleteBusyIds((prev) => prev.filter((itemId) => itemId !== id));
    }
  }

  const taxKinds = new Set<DocumentKind>(["w2", "tax_1099"]);
  const taxRows = (history.data ?? []).filter((row) =>
    taxKinds.has(row.kind as DocumentKind),
  );

  return (
    <Card>
      <CardHeader className="flex-row items-start justify-between gap-3">
        <div className="space-y-1">
          <CardTitle className="flex items-center gap-2">
            <FileText className="size-4" />
            Tax document import history
          </CardTitle>
          <CardDescription>
            Every committed W-2 and 1099 upload, newest first. Deleting a row
            removes the audit entry only; the tax record stays in the Tax
            Center.
          </CardDescription>
        </div>
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={history.reload}
          disabled={history.loading}
        >
          <RefreshCw className={cn("size-3.5", history.loading && "animate-spin")} />
          Refresh
        </Button>
      </CardHeader>
      <CardContent className="space-y-3">
        {history.loading && !history.data && (
          <LoadingState label="Loading tax document history…" />
        )}
        {history.error && !history.data && (
          <ErrorState message={history.error} onRetry={history.reload} />
        )}

        {!history.loading && history.data && taxRows.length === 0 && (
          <EmptyState
            title="No tax documents yet"
            description="Commit a W-2 or 1099 above and its audit row will appear here."
          />
        )}

        {taxRows.length > 0 && (
          <ul className="space-y-2">
            {taxRows.map((row) => (
              <li
                key={row.id}
                className="flex flex-wrap items-center justify-between gap-2 rounded-lg border bg-muted/30 p-2"
              >
                <div className="min-w-0 space-y-0.5">
                  <p className="truncate font-mono text-sm">{row.filename}</p>
                  <p className="text-xs text-muted-foreground">
                    {formatDateTime(row.created_at)} · {row.status}
                    {row.warnings.length > 0 && (
                      <Badge variant="warning" className="ml-2">
                        {row.warnings.length} warning
                        {row.warnings.length === 1 ? "" : "s"}
                      </Badge>
                    )}
                  </p>
                </div>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  className="text-destructive hover:text-destructive"
                  onClick={() => void deleteDocument(row.id)}
                  disabled={deleteBusyIds.includes(row.id)}
                >
                  <Trash2 className="size-3.5" />
                  {deleteBusyIds.includes(row.id) ? "Deleting…" : "Delete"}
                </Button>
              </li>
            ))}
          </ul>
        )}

        {deleteError && (
          <Alert variant="destructive">
            <TriangleAlert className="size-4" />
            <AlertTitle>Could not delete import</AlertTitle>
            <AlertDescription>{deleteError}</AlertDescription>
          </Alert>
        )}
      </CardContent>
    </Card>
  );
}

/**
 * Latest mortgage statement summary for Payments Settings: the committed
 * statement's money split as a definition list plus its audit row with
 * delete, and a "Seed monthly schedule" button that turns the latest
 * statement into a monthly Mortgage recurring schedule. Empty state when
 * nothing has been imported yet.
 */
export function MortgageSummaryCard({
  onScheduleSeeded,
}: {
  onScheduleSeeded?: () => void;
}) {
  const statements = useAsyncData(
    () => api.get<MortgageStatement[]>("/api/documents/mortgage-statements"),
    [],
  );
  const [deleteBusy, setDeleteBusy] = useState(false);
  const [seedBusy, setSeedBusy] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  async function deleteStatement(target: { id: number; fingerprint: string }) {
    setDeleteBusy(true);
    setActionError(null);
    try {
      // Delete the newest audit row for this statement's fingerprint;
      // mortgage statements themselves are insert-only and stay.
      const history = await api.get<DocumentImport[]>("/api/documents");
      const audit = history.find(
        (row) =>
          row.kind === "mortgage" && row.source_sha256 === target.fingerprint,
      );
      if (audit === undefined) {
        throw new Error("The audit row for this statement was already deleted.");
      }
      await api.delete<{ deleted: boolean }>(`/api/documents/${audit.id}`);
      toast.success("Mortgage statement deleted");
      statements.reload();
    } catch (err) {
      setActionError(safeErrorMessage(err));
    } finally {
      setDeleteBusy(false);
    }
  }

  async function seedMonthlySchedule(target: MortgageStatement) {
    setSeedBusy(true);
    setActionError(null);
    try {
      const suggestion = await api.get<MortgageSuggestion>(
        `/api/documents/mortgage-statements/${target.id}/schedule-suggestion`,
      );
      await api.post<RecurringEntry>("/api/tracker/recurring", {
        kind: suggestion.kind,
        ...mortgageScheduleSeed(suggestion),
      });
      toast.success("Mortgage schedule seeded — edit it in Recurring schedules.");
      onScheduleSeeded?.();
    } catch (err) {
      setActionError(safeErrorMessage(err));
    } finally {
      setSeedBusy(false);
    }
  }

  const latest = (statements.data ?? [])[0] ?? null;
  const summaryRows =
    latest !== null
      ? mortgageSummaryRows({
          lender: latest.lender,
          loan_number: latest.loan_number,
          statement_date: latest.statement_date,
          due_day: latest.due_day,
          total_payment: latest.total_payment,
          principal: latest.principal,
          interest: latest.interest,
          escrow: latest.escrow,
          remaining_balance: latest.remaining_balance,
          interest_rate_percent: latest.interest_rate_percent,
        })
      : [];

  return (
    <Card>
      <CardHeader className="flex-row items-start justify-between gap-3">
        <div className="space-y-1">
          <CardTitle className="flex items-center gap-2">
            <Home className="size-4" />
            Latest mortgage statement
          </CardTitle>
          <CardDescription>
            The most recently committed statement's payment split and balance,
            straight from extraction.
          </CardDescription>
        </div>
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={statements.reload}
          disabled={statements.loading}
        >
          <RefreshCw
            className={cn("size-3.5", statements.loading && "animate-spin")}
          />
          Refresh
        </Button>
      </CardHeader>
      <CardContent className="space-y-4">
        {statements.loading && !statements.data && (
          <LoadingState label="Loading mortgage statements…" />
        )}
        {statements.error && !statements.data && (
          <ErrorState message={statements.error} onRetry={statements.reload} />
        )}

        {!statements.loading && statements.data && latest === null && (
          <EmptyState
            title="No mortgage statements yet"
            description="Import a mortgage statement below and its summary will appear here."
          />
        )}

        {latest !== null && (
          <>
            <dl className="grid gap-x-6 gap-y-1.5 rounded-lg border bg-muted/30 p-3 text-sm sm:grid-cols-2">
              {summaryRows.map((row) => (
                <div
                  key={row.label}
                  className="flex items-baseline justify-between gap-3"
                >
                  <dt className="text-muted-foreground">{row.label}</dt>
                  <dd className="text-right font-medium">{row.value}</dd>
                </div>
              ))}
            </dl>

            <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border bg-muted/30 p-2">
              <p className="text-xs text-muted-foreground">
                Audit row · {formatDateTime(latest.created_at)} ·{" "}
                <span className="font-mono">
                  {latest.source_sha256.slice(0, 8)}…
                </span>
              </p>
              <div className="flex flex-wrap items-center gap-2">
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={() => void seedMonthlySchedule(latest)}
                  disabled={seedBusy}
                >
                  <CalendarDays className="size-3.5" />
                  {seedBusy ? "Seeding…" : "Seed monthly schedule"}
                </Button>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  className="text-destructive hover:text-destructive"
                  onClick={() =>
                    void deleteStatement({
                      id: latest.id,
                      fingerprint: latest.source_sha256,
                    })
                  }
                  disabled={deleteBusy}
                >
                  <Trash2 className="size-3.5" />
                  {deleteBusy ? "Deleting…" : "Delete"}
                </Button>
              </div>
            </div>
          </>
        )}

        {actionError && (
          <Alert variant="destructive">
            <TriangleAlert className="size-4" />
            <AlertTitle>Action failed</AlertTitle>
            <AlertDescription>{actionError}</AlertDescription>
          </Alert>
        )}
      </CardContent>
    </Card>
  );
}