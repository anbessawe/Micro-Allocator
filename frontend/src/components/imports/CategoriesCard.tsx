import { useState } from "react";
import { Tags, Trash2, TriangleAlert } from "lucide-react";
import { toast } from "sonner";

import { EmptyState } from "@/components/common/States";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { api } from "@/lib/api";
import { safeErrorMessage } from "@/lib/format";
import {
  categoryUsageLine,
  defaultReplacementName,
} from "@/lib/importQueue";
import type { Category } from "@/types";

/** Human label for a category's sign class (S2: three classes; §12.7c:
 *  a sign-agnostic category is income-side — money back into the card). */
function categoryKindLabel(category: Category): string {
  if (category.is_transfer) return "transfer";
  if (category.sign_agnostic) return "income";
  return category.is_income ? "income" : "payment";
}

export interface CategoriesCardProps {
  /** The page owns the category fetch (``GET /api/tracker/categories``). */
  categories: Category[];
  /** Called after a successful delete so the page refetches the categories. */
  onDeleted: () => void;
}

/** Rows per category moved by a successful delete (the API result shape). */
interface CategoryDeleteResult {
  deleted: boolean;
  moved: number;
  replacement: string;
}

/**
 * Category list with a two-step delete (§12.2 rules tab): each row shows
 * the category's sign and its usage — the backend's ``usage_count``, which
 * already sums transactions, merchant rules and recurring schedules by
 * exact category name. Deleting opens an inline confirm whose replacement
 * Select is pre-filled with "Uncategorized"; the confirm POSTs
 * ``{ replacement }`` and ``onDeleted`` refreshes the page's category list.
 * Nothing in the card loads asynchronously — the page owns the loading and
 * error states for the category list.
 */
export function CategoriesCard({ categories, onDeleted }: CategoriesCardProps) {
  const [confirmId, setConfirmId] = useState<number | null>(null);
  const [replacements, setReplacements] = useState<Record<number, string>>({});
  const [busyIds, setBusyIds] = useState<number[]>([]);
  const [deleteError, setDeleteError] = useState<string | null>(null);

  function usageCountFor(category: Category): number {
    return category.usage_count;
  }

  function openConfirm(category: Category): void {
    setDeleteError(null);
    setConfirmId(category.id);
    setReplacements((prev) =>
      prev[category.id] === undefined
        ? { ...prev, [category.id]: defaultReplacementName(categories, category) }
        : prev,
    );
  }

  function cancelConfirm(): void {
    setConfirmId(null);
    setDeleteError(null);
  }

  async function confirmDelete(category: Category): Promise<void> {
    const replacement = replacements[category.id];
    if (replacement === undefined) return;
    setBusyIds((prev) => [...prev, category.id]);
    setDeleteError(null);
    try {
      const result = await api.delete<CategoryDeleteResult>(
        `/api/tracker/categories/${category.id}`,
        { replacement },
      );
      toast.success(
        `"${category.name}" deleted — ${result.moved} row(s) moved to "${result.replacement}".`,
      );
      setConfirmId(null);
      onDeleted();
    } catch (err) {
      setDeleteError(safeErrorMessage(err));
    } finally {
      setBusyIds((prev) => prev.filter((id) => id !== category.id));
    }
  }

  // Only names on the CURRENT list are valid targets (the deleted category
  // itself is excluded); sorted alphabetically for a stable menu.
  const otherNames = categories
    .filter((category) => category.id !== confirmId)
    .map((category) => category.name)
    .sort((left, right) => left.localeCompare(right));

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <Tags className="size-4" />
          Categories
        </CardTitle>
        <CardDescription>
          Every category with its usage across transactions, merchant rules
          and recurring schedules. Deleting a category moves its rows to a
          replacement category — or back to "Uncategorized".
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-5">
        {categories.length === 0 && (
          <EmptyState
            title="No categories"
            description="Categories are seeded automatically; they appear here once loaded."
          />
        )}

        {categories.length > 0 && (
          <ul className="space-y-2">
            {categories.map((category) => {
              const usage = usageCountFor(category);
              const confirming = confirmId === category.id;
              const busy = busyIds.includes(category.id);
              return (
                <li
                  key={category.id}
                  className="space-y-2 rounded-lg border bg-muted/30 p-2"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="min-w-0 space-y-0.5">
                      <p className="truncate text-sm font-medium">
                        {category.name}{" "}
                        <span className="text-xs font-normal text-muted-foreground">
                          · {categoryKindLabel(category)} ·{" "}
                          {categoryUsageLine(usage)}
                        </span>
                      </p>
                      {category.description !== "" && (
                        <p className="truncate text-xs text-muted-foreground">
                          {category.description}
                        </p>
                      )}
                    </div>
                    {!confirming && (
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        className="text-destructive hover:text-destructive"
                        aria-label={`Delete "${category.name}"`}
                        onClick={() => openConfirm(category)}
                      >
                        <Trash2 className="size-3.5" />
                        Delete
                      </Button>
                    )}
                  </div>

                  {confirming && (
                    <div className="space-y-2 rounded-md border bg-background p-2">
                      <p className="text-sm">
                        {usage === 1
                          ? "1 row uses this category — move it to"
                          : `${usage} rows use this category — move them to`}
                      </p>
                      <div className="flex flex-wrap items-center gap-2">
                        <Select
                          value={replacements[category.id] ?? ""}
                          onValueChange={(value) =>
                            setReplacements((prev) => ({
                              ...prev,
                              [category.id]: value,
                            }))
                          }
                        >
                          <SelectTrigger
                            className="w-56"
                            aria-label={`Replacement for "${category.name}"`}
                          >
                            <SelectValue placeholder="Replacement" />
                          </SelectTrigger>
                          <SelectContent>
                            {otherNames.map((name) => (
                              <SelectItem key={name} value={name}>
                                {name}
                              </SelectItem>
                            ))}
                          </SelectContent>
                        </Select>
                        <Button
                          type="button"
                          variant="ghost"
                          size="sm"
                          onClick={cancelConfirm}
                        >
                          Cancel
                        </Button>
                        <Button
                          type="button"
                          variant="destructive"
                          size="sm"
                          disabled={busy}
                          onClick={() => void confirmDelete(category)}
                        >
                          {busy ? "Deleting…" : `Delete "${category.name}"`}
                        </Button>
                      </div>
                    </div>
                  )}
                </li>
              );
            })}
          </ul>
        )}

        {deleteError !== null && (
          <Alert variant="destructive">
            <TriangleAlert className="size-4" />
            <AlertTitle>Could not delete category</AlertTitle>
            <AlertDescription>{deleteError}</AlertDescription>
          </Alert>
        )}
      </CardContent>
    </Card>
  );
}