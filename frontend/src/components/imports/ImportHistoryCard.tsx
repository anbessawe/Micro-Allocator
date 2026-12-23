import { useState } from "react";
import { RefreshCw, Trash2, Undo2 } from "lucide-react";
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
import {
  batchDisplayName,
  batchSourceLabel,
  purgeToastMessage,
  revertConfirmMessage,
  revertToastMessage,
} from "@/lib/imports";
import { formatDateTime, safeErrorMessage } from "@/lib/format";
import { useAsyncData } from "@/lib/hooks";
import type {
  ImportBatch,
  ImportBatchPurgeResult,
  ImportBatchRevertResult,
} from "@/types";

/**
 * Import history: every CSV/statement commit as one batch row with a
 * two-step-confirm Revert action. Reverting deletes the batch's tracker
 * transactions and stamps ``reverted_at`` so the same file can be
 * re-imported cleanly. Only tracker transactions are touched. The
 * "Clear history" action removes the reverted ghost rows (their
 * transactions are already gone) so the history shows only live imports.
 *
 * §12.7zh superseded: the consolidated ``ImportsHistoryCard`` (batches +
 * document audit rows in ONE table) is what the History tab renders; this
 * card is kept for any surface that wants the batch-only view.
 */
export function ImportHistoryCard() {
  const batches = useAsyncData(() => api.get<ImportBatch[]>("/api/imports/batches"), []);
  const [revertingId, setRevertingId] = useState<number | null>(null);
  const [confirmingId, setConfirmingId] = useState<number | null>(null);
  const [revertError, setRevertError] = useState<string | null>(null);
  const [purging, setPurging] = useState(false);
  const [confirmPurge, setConfirmPurge] = useState(false);
  const [purgeError, setPurgeError] = useState<string | null>(null);

  const revertedCount = (batches.data ?? []).filter(
    (batch) => batch.reverted_at !== null,
  ).length;

  async function handleRevert(batch: ImportBatch) {
    setRevertingId(batch.id);
    setRevertError(null);
    try {
      const result = await api.post<ImportBatchRevertResult>(
        `/api/imports/batches/${batch.id}/revert`,
      );
      toast.success(revertToastMessage(batch, result.reverted));
      setConfirmingId(null);
      batches.reload();
    } catch (err) {
      setRevertError(safeErrorMessage(err));
    } finally {
      setRevertingId(null);
    }
  }

  async function handlePurge() {
    setPurging(true);
    setPurgeError(null);
    try {
      const result = await api.post<ImportBatchPurgeResult>(
        "/api/imports/batches/purge",
      );
      toast.success(purgeToastMessage(result.purged));
      setConfirmPurge(false);
      batches.reload();
    } catch (err) {
      setPurgeError(safeErrorMessage(err));
    } finally {
      setPurging(false);
    }
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <RefreshCw className="size-4" />
          Import batches
        </CardTitle>
        <CardDescription>
          Every committed batch import. Revert deletes the batch&apos;s
          transactions so the same file can be re-imported cleanly.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {revertError && (
          <Alert variant="destructive">
            <AlertTitle>Revert failed</AlertTitle>
            <AlertDescription>{revertError}</AlertDescription>
          </Alert>
        )}
        {purgeError && (
          <Alert variant="destructive">
            <AlertTitle>Clear history failed</AlertTitle>
            <AlertDescription>{purgeError}</AlertDescription>
          </Alert>
        )}

        {batches.loading && !batches.data && (
          <LoadingState label="Loading import history…" />
        )}
        {batches.error && !batches.data && (
          <ErrorState message={batches.error} onRetry={batches.reload} />
        )}
        {batches.data && batches.data.length === 0 && (
          <EmptyState
            title="No imports yet."
            description="Commit a CSV or bank-statement import and it will appear here with a revert option."
          />
        )}

        {batches.data && batches.data.length > 0 && (
          <>
            {revertedCount > 0 && (
              <div className="flex justify-end">
                {confirmPurge ? (
                  <div className="flex items-center gap-2">
                    <Button
                      type="button"
                      variant="destructive"
                      size="sm"
                      disabled={purging}
                      aria-label={`Remove ${revertedCount} reverted ${
                        revertedCount === 1 ? "batch" : "batches"
                      } from history`}
                      onClick={() => void handlePurge()}
                    >
                      <Trash2 className="size-3.5" />
                      {purging ? "Removing…" : "Confirm"}
                    </Button>
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      disabled={purging}
                      onClick={() => setConfirmPurge(false)}
                    >
                      Cancel
                    </Button>
                  </div>
                ) : (
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    aria-label={`Clear history of ${revertedCount} reverted ${
                      revertedCount === 1 ? "batch" : "batches"
                    }`}
                    onClick={() => setConfirmPurge(true)}
                  >
                    <Trash2 className="size-3.5" />
                    Clear history
                  </Button>
                )}
              </div>
            )}
            <div className="overflow-x-auto rounded-md border">
              <table className="w-full text-sm">
              <thead>
                <tr className="border-b bg-muted/40 text-left text-xs text-muted-foreground">
                  <th className="px-3 py-2 font-medium">Date</th>
                  <th className="px-3 py-2 font-medium">File</th>
                  <th className="px-3 py-2 font-medium">Source</th>
                  <th className="px-3 py-2 font-medium">Account</th>
                  <th className="px-3 py-2 font-medium">Rows</th>
                  <th className="px-3 py-2 font-medium">Status</th>
                  <th className="px-3 py-2 font-medium">Revert</th>
                </tr>
              </thead>
              <tbody>
                {batches.data.map((batch) => (
                  <tr key={batch.id} className="border-b last:border-0">
                    <td className="whitespace-nowrap px-3 py-2">
                      {formatDateTime(batch.created_at)}
                    </td>
                    <td className="px-3 py-2 font-medium">
                      {batchDisplayName(batch)}
                    </td>
                    <td className="px-3 py-2">
                      <Badge variant="outline">{batchSourceLabel(batch)}</Badge>
                      <span className="ml-2 text-muted-foreground">
                        {batch.source_label}
                      </span>
                    </td>
                    <td className="px-3 py-2">
                      {batch.account === "" ? (
                        <span className="text-muted-foreground">—</span>
                      ) : (
                        batch.account
                      )}
                    </td>
                    <td className="px-3 py-2">{batch.transaction_count}</td>
                    <td className="px-3 py-2">
                      {batch.reverted_at !== null ? (
                        <Badge variant="secondary">Reverted</Badge>
                      ) : (
                        <span className="text-muted-foreground">Active</span>
                      )}
                    </td>
                    <td className="px-3 py-2">
                      {batch.reverted_at === null && (
                        <div className="flex items-center gap-2">
                          {confirmingId === batch.id ? (
                            <>
                              <Button
                                type="button"
                                variant="destructive"
                                size="sm"
                                disabled={revertingId === batch.id}
                                aria-label={revertConfirmMessage(batch)}
                                onClick={() => void handleRevert(batch)}
                              >
                                <Undo2 className="size-3.5" />
                                {revertingId === batch.id ? "Reverting…" : "Confirm revert"}
                              </Button>
                              <Button
                                type="button"
                                variant="ghost"
                                size="sm"
                                disabled={revertingId === batch.id}
                                aria-label={`Cancel revert of ${batchDisplayName(batch)}`}
                                onClick={() => setConfirmingId(null)}
                              >
                                Cancel
                              </Button>
                            </>
                          ) : (
                            <Button
                              type="button"
                              variant="outline"
                              size="sm"
                              aria-label={`Revert import ${batchDisplayName(batch)}`}
                              onClick={() => setConfirmingId(batch.id)}
                            >
                              Revert
                            </Button>
                          )}
                        </div>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            </div>
          </>
        )}
      </CardContent>
    </Card>
  );
}