import { useState } from "react";
import { TriangleAlert } from "lucide-react";

import { AiCategorySuggestionsCard } from "@/components/imports/AiCategorySuggestionsCard";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Field } from "@/components/forms/Field";
import { Input } from "@/components/ui/input";
import {
  categoryNameExists,
  fallbackRows,
  isIncomeAmount,
  newCategoryGroups,
  signCompatibleNames,
} from "@/lib/imports";
import { safeErrorMessage } from "@/lib/format";
import type {
  AiCategorySuggestion,
  Category,
  ImportPreview,
} from "@/types";

/** Up to this many example descriptions per proposed-new-category block. */
const MAX_EXAMPLE_ROWS = 3;

export interface CategoryMappingPanelProps {
  preview: ImportPreview;
  categories: Category[];
  /** Per-line category overrides keyed by the preview row's line number. */
  overrides: Record<number, string>;
  onOverride: (line: number, category: string) => void;
  onCreateCategory: (name: string, isIncome: boolean) => Promise<void>;
  onMapAlias: (bankCategory: string, category: string) => Promise<void>;
  /** §12.7y-next: ask the AI for category + rule proposals for the preview's
   *  unruled rows. ``error`` is the backend's fail-safe string (shown
   *  inline); a thrown rejection renders the inline destructive alert. */
  onSuggest?: () => Promise<{ suggestions: AiCategorySuggestion[]; error: string }>;
  /** §12.7y-next: seed one accepted proposal (category + rule). A thrown
   *  rejection renders the inline destructive alert. */
  onAcceptSuggestion?: (suggestion: AiCategorySuggestion) => Promise<void>;
  /** Disables every control while a create/map/re-preview is in flight. */
  busy?: boolean;
}

/**
 * Resolve a CSV preview's unresolved categories (§12.1): one block per
 * proposed-new bank category with a Create / Map-to-existing decision plus
 * per-row overrides, a "Needs review" section for the sign-fallback rows,
 * and (§12.7y-next) the AI suggestion card for the unruled rows. Callback
 * rejections render as an inline destructive alert.
 */
export function CategoryMappingPanel({
  preview,
  categories,
  overrides,
  onOverride,
  onCreateCategory,
  onMapAlias,
  onSuggest,
  onAcceptSuggestion,
  busy = false,
}: CategoryMappingPanelProps) {
  const groups = newCategoryGroups(preview);
  const needsReview = fallbackRows(preview);
  const [mapSelections, setMapSelections] = useState<Record<string, string>>({});
  /** Typed create name per group keyed by the group key — lazily seeded with
   *  the bank label so the common one-click Create stays one click. */
  const [typedNames, setTypedNames] = useState<Record<string, string>>({});
  const [actionError, setActionError] = useState<string | null>(null);
  const [busyAction, setBusyAction] = useState<string | null>(null);

  async function runAction(actionKey: string, action: () => Promise<void>) {
    setBusyAction(actionKey);
    setActionError(null);
    try {
      await action();
    } catch (err) {
      setActionError(safeErrorMessage(err));
    } finally {
      setBusyAction(null);
    }
  }

  /** The group's typed create name — the bank label until the user edits it. */
  function typedNameFor(key: string, fallback: string): string {
    return typedNames[key] ?? fallback;
  }

  if (
    groups.length === 0 &&
    needsReview.length === 0 &&
    onSuggest === undefined
  ) {
    return null;
  }

  return (
    <div className="space-y-4">
      {actionError && (
        <Alert variant="destructive">
          <TriangleAlert className="size-4" />
          <AlertTitle>Category decision failed</AlertTitle>
          <AlertDescription>{actionError}</AlertDescription>
        </Alert>
      )}

      {onSuggest !== undefined && (
        <AiCategorySuggestionsCard
          onSuggest={onSuggest}
          onAcceptSuggestion={onAcceptSuggestion}
          busy={busy}
        />
      )}

      {groups.length > 0 && (
        <div className="space-y-3 rounded-lg border border-dashed p-3">
          <div className="space-y-1">
            <div className="text-sm font-medium">
              New bank categories ({groups.length})
            </div>
            <p className="text-xs text-muted-foreground">
              These rows carry a bank category the app does not have yet.
              Create a category, map the label to an existing one, or override
              each row — unresolved rows are left out of the import.
            </p>
          </div>
          <div className="space-y-3">
            {groups.map((group) => {
              const key = `${group.name}\u0000${group.isIncome ? "income" : "payment"}`;
              const bankCategory = group.bankCategory ?? group.name;
              const typedName = typedNameFor(key, group.name);
              const trimmedName = typedName.trim();
              const nameExists = categoryNameExists(categories, typedName);
              const signLabel = group.isIncome ? "income" : "payment";
              const mapOptions = signCompatibleNames(categories, group.isIncome);
              const examples = group.rows.slice(0, MAX_EXAMPLE_ROWS);
              const createDisabled =
                busy || trimmedName === "" || nameExists;
              return (
                <div
                  key={key}
                  className="space-y-2 rounded-md border bg-muted/30 p-2"
                >
                  <div className="space-y-0.5">
                    <p className="text-sm font-medium">
                      New "{group.name}" · {group.rows.length} row(s) ·{" "}
                      {signLabel}
                    </p>
                    <ul className="space-y-0.5 text-xs text-muted-foreground">
                      {examples.map((row) => (
                        <li key={row.line} className="truncate">
                          Line {row.line}:{" "}
                          {row.description || "(no description)"}
                        </li>
                      ))}
                      {group.rows.length > examples.length && (
                        <li>
                          … and {group.rows.length - examples.length} more
                        </li>
                      )}
                    </ul>
                  </div>
                  <Field
                    label={`Create as (${signLabel})`}
                    htmlFor={`create-name-${key}`}
                    className="max-w-md"
                  >
                    <Input
                      id={`create-name-${key}`}
                      value={typedName}
                      onChange={(event) =>
                        setTypedNames((prev) => ({
                          ...prev,
                          [key]: event.target.value,
                        }))
                      }
                      disabled={busy}
                    />
                  </Field>
                  <div className="flex flex-wrap items-center gap-2">
                    <Button
                      type="button"
                      size="sm"
                      disabled={createDisabled}
                      onClick={() =>
                        void runAction(`create:${key}`, () =>
                          onCreateCategory(trimmedName, group.isIncome),
                        )
                      }
                    >
                      {busyAction === `create:${key}`
                        ? "Creating…"
                        : "Create category"}
                    </Button>
                    {trimmedName === "" && (
                      <span className="text-xs text-muted-foreground">
                        Type a category name to create it
                      </span>
                    )}
                    {trimmedName !== "" && nameExists && (
                      <span className="text-xs text-muted-foreground">
                        A category named "{trimmedName}" already exists — map
                        it or override rows
                      </span>
                    )}
                    <Select
                      value={mapSelections[key] ?? ""}
                      onValueChange={(value) =>
                        setMapSelections((prev) => ({ ...prev, [key]: value }))
                      }
                      disabled={busy || mapOptions.length === 0}
                    >
                      <SelectTrigger
                        className="w-48"
                        aria-label={`Map "${group.name}" to an existing category`}
                      >
                        <SelectValue placeholder="Map to existing…" />
                      </SelectTrigger>
                      <SelectContent>
                        {mapOptions.map((name) => (
                          <SelectItem key={name} value={name}>
                            {name}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      disabled={busy || !mapSelections[key]}
                      onClick={() => {
                        const target = mapSelections[key];
                        if (target === undefined) return;
                        void runAction(`map:${key}`, () =>
                          onMapAlias(bankCategory, target),
                        );
                      }}
                    >
                      {busyAction === `map:${key}` ? "Mapping…" : "Map"}
                    </Button>
                  </div>
                  <div className="grid gap-2 md:grid-cols-2">
                    {group.rows.map((row) => (
                      <div
                        key={row.line}
                        className="flex items-center justify-between gap-2 rounded-md border bg-background p-2"
                      >
                        <p className="min-w-0 truncate text-sm">
                          Line {row.line}:{" "}
                          {row.description || "(no description)"}
                        </p>
                        <Select
                          value={overrides[row.line] ?? ""}
                          onValueChange={(value) => onOverride(row.line, value)}
                          disabled={busy}
                        >
                          <SelectTrigger
                            className="w-40"
                            aria-label={`Category for line ${row.line}`}
                          >
                            <SelectValue placeholder="Override" />
                          </SelectTrigger>
                          <SelectContent>
                            {mapOptions.map((name) => (
                              <SelectItem key={name} value={name}>
                                {name}
                              </SelectItem>
                            ))}
                          </SelectContent>
                        </Select>
                      </div>
                    ))}
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}

      {needsReview.length > 0 && (
        <div className="space-y-3 rounded-lg border border-dashed p-3">
          <div className="space-y-1">
            <div className="text-sm font-medium">
              Needs review ({needsReview.length})
            </div>
            <p className="text-xs text-muted-foreground">
              These categories were guessed from the transaction sign. Confirm
              or change each one before importing.
            </p>
          </div>
          <div className="grid gap-3 md:grid-cols-2">
            {needsReview.map((row) => (
              <div
                key={row.line}
                className="flex items-end gap-2 rounded-md border bg-muted/30 p-2"
              >
                <div className="min-w-0 flex-1 space-y-1">
                  <p className="truncate text-sm font-medium">
                    Line {row.line}: {row.description || "(no description)"}
                  </p>
                  <p className="font-mono text-xs text-muted-foreground">
                    {row.amount || "—"} · {row.date || "—"}
                  </p>
                </div>
                <Select
                  value={overrides[row.line] ?? row.category ?? ""}
                  onValueChange={(value) => onOverride(row.line, value)}
                  disabled={busy}
                >
                  <SelectTrigger
                    className="w-44"
                    aria-label={`Category for line ${row.line}`}
                  >
                    <SelectValue placeholder="Category" />
                  </SelectTrigger>
                  <SelectContent>
                    {signCompatibleNames(
                      categories,
                      isIncomeAmount(row.amount),
                    ).map((name) => (
                      <SelectItem key={name} value={name}>
                        {name}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}