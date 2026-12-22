import { useState } from "react";
import { FileText, RefreshCw, Trash2, TriangleAlert } from "lucide-react";
import { toast } from "sonner";

import { EmptyState, ErrorState, LoadingState } from "@/components/common/States";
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
import { api } from "@/lib/api";
import { kindLabel } from "@/lib/documents";
import { formatDateTime, safeErrorMessage } from "@/lib/format";
import { useAsyncData } from "@/lib/hooks";
import { cn } from "@/lib/utils";
import type { DocumentImport, DocumentKind } from "@/types";

/**
 * §12.2 hub: the generalized document-import history — every
 * `GET /api/documents` audit row (all kinds, not just the tax documents).
 * Deleting a row removes the audit entry only; the committed records stay.
 * Generalized from the old `TaxDocumentsHistoryCard`.
 */
export function DocumentImportsHistoryCard() {
  const history = useAsyncData(() => api.get<DocumentImport[]>("/api/documents"), []);
  const [deleteBusyIds, setDeleteBusyIds] = useState<number[]>([]);
  const [deleteError, setDeleteError] = useState<string | null>(null);

  async function deleteDocument(id: number) {
    setDeleteBusyIds((prev) => [...prev, id]);
    setDeleteError(null);
    try {
      await api.delete<{ deleted: boolean }>(`/api/documents/${id}`);
      toast.success("Document import deleted from history");
      history.reload();
    } catch (err) {
      setDeleteError(safeErrorMessage(err));
    } finally {
      setDeleteBusyIds((prev) => prev.filter((itemId) => itemId !== id));
    }
  }

  /** Audit rows carry the raw kind string; label unknown kinds defensively. */
  function kindBadgeLabel(kind: string): string {
    const known: DocumentKind[] = ["w2", "tax_1099", "mortgage", "bank_statement"];
    return known.includes(kind as DocumentKind)
      ? kindLabel(kind as DocumentKind)
      : kind;
  }

  const rows = history.data ?? [];

  return (
    <Card>
      <CardHeader className="flex-row items-start justify-between gap-3">
        <div className="space-y-1">
          <CardTitle className="flex items-center gap-2">
            <FileText className="size-4" />
            Document import history
          </CardTitle>
          <CardDescription>
            Every committed document import (statements, W-2s, 1099s), newest
            first. Deleting a row removes the audit entry only — the committed
            records stay.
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
          <LoadingState label="Loading document history…" />
        )}
        {history.error && !history.data && (
          <ErrorState message={history.error} onRetry={history.reload} />
        )}

        {!history.loading && history.data && rows.length === 0 && (
          <EmptyState
            title="No document imports yet"
            description="Commit a statement or tax document from the import inbox and its audit row will appear here."
          />
        )}

        {rows.length > 0 && (
          <ul className="space-y-2">
            {rows.map((row) => (
              <li
                key={row.id}
                className="flex flex-wrap items-center justify-between gap-2 rounded-lg border bg-muted/30 p-2"
              >
                <div className="min-w-0 space-y-0.5">
                  <p className="truncate font-mono text-sm">{row.filename}</p>
                  <p className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                    <Badge variant="outline">{kindBadgeLabel(row.kind)}</Badge>
                    <span>
                      {formatDateTime(row.created_at)} · {row.status}
                    </span>
                    {row.warnings.length > 0 && (
                      <Badge variant="warning">
                        {row.warnings.length} warning
                        {row.warnings.length === 1 ? "" : "s"}
                      </Badge>
                    )}
                  </p>
                  {/* The stored commit-time notes, spelled out: the badge
                      above only counts them, so without this list the
                      warnings were unreadable (auto-created accounts,
                      skipped zero-amount rows, low-confidence OCR pages). */}
                  {row.warnings.length > 0 && (
                    <ul className="list-disc space-y-0.5 pl-5 text-xs text-muted-foreground">
                      {row.warnings.map((warning, index) => (
                        <li key={`${row.id}-warning-${index}`}>{warning}</li>
                      ))}
                    </ul>
                  )}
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