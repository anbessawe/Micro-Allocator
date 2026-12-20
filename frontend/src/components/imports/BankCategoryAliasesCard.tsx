import { useState } from "react";
import { RefreshCw, Tags, Trash2, TriangleAlert } from "lucide-react";
import { toast } from "sonner";

import { EmptyState, ErrorState, LoadingState } from "@/components/common/States";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { api } from "@/lib/api";
import { safeErrorMessage } from "@/lib/format";
import { useAsyncData } from "@/lib/hooks";
import { cn } from "@/lib/utils";
import type { ImportAliasesResponse } from "@/types";

/**
 * Read-only-ish list of the persisted bank-category mappings (kv_state):
 * each row shows the bank label → app category with a per-row Delete. The
 * CSV import card can trigger ``reload`` after mapping a new alias so this
 * list stays in sync.
 */
export function BankCategoryAliasesCard({ reloadNonce }: { reloadNonce?: number }) {
  const aliases = useAsyncData<ImportAliasesResponse>(
    () => api.get<ImportAliasesResponse>("/api/imports/aliases"),
    [reloadNonce ?? 0],
  );
  const [deleteBusyKeys, setDeleteBusyKeys] = useState<string[]>([]);
  const [deleteError, setDeleteError] = useState<string | null>(null);

  async function deleteAlias(key: string, bankCategory: string) {
    setDeleteBusyKeys((prev) => [...prev, key]);
    setDeleteError(null);
    try {
      await api.delete<{ deleted: boolean }>(
        `/api/imports/aliases/${encodeURIComponent(key)}`,
      );
      toast.success(`"${bankCategory}" mapping deleted`);
      aliases.reload();
    } catch (err) {
      setDeleteError(safeErrorMessage(err));
    } finally {
      setDeleteBusyKeys((prev) => prev.filter((itemKey) => itemKey !== key));
    }
  }

  const aliasList = aliases.data?.aliases ?? [];

  return (
    <Card>
      <CardHeader className="flex-row items-start justify-between gap-3">
        <div className="space-y-1">
          <CardTitle className="flex items-center gap-2">
            <Tags className="size-4" />
            Bank-category mappings
          </CardTitle>
          <CardDescription>
            Saved "map to existing" decisions: when a statement carries one of
            these bank labels, the CSV importer maps it to the listed category
            automatically. Mappings are shared by every account.
          </CardDescription>
        </div>
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={aliases.reload}
          disabled={aliases.loading}
        >
          <RefreshCw className={cn("size-3.5", aliases.loading && "animate-spin")} />
          Refresh
        </Button>
      </CardHeader>
      <CardContent className="space-y-5">
        {aliases.loading && !aliases.data && (
          <LoadingState label="Loading bank-category mappings…" />
        )}
        {aliases.error && !aliases.data && (
          <ErrorState message={aliases.error} onRetry={aliases.reload} />
        )}

        {!aliases.loading && aliases.data && aliasList.length === 0 && (
          <EmptyState
            title="No bank-category mappings yet"
            description="Map a proposed-new bank category to an existing one during a CSV import and it will appear here."
          />
        )}

        {aliasList.length > 0 && (
          <ul className="space-y-2">
            {aliasList.map((alias) => (
              <li
                key={alias.key}
                className="flex flex-wrap items-center justify-between gap-2 rounded-lg border bg-muted/30 p-2"
              >
                <div className="min-w-0 space-y-0.5">
                  <p className="truncate font-mono text-sm">{alias.bank_category}</p>
                  <p className="text-xs text-muted-foreground">
                    → {alias.category}
                  </p>
                </div>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  className="text-destructive hover:text-destructive"
                  onClick={() => void deleteAlias(alias.key, alias.bank_category)}
                  disabled={deleteBusyKeys.includes(alias.key)}
                >
                  <Trash2 className="size-3.5" />
                  {deleteBusyKeys.includes(alias.key) ? "Deleting…" : "Delete"}
                </Button>
              </li>
            ))}
          </ul>
        )}

        {deleteError && (
          <Alert variant="destructive">
            <TriangleAlert className="size-4" />
            <AlertTitle>Could not delete mapping</AlertTitle>
            <AlertDescription>{deleteError}</AlertDescription>
          </Alert>
        )}
      </CardContent>
    </Card>
  );
}