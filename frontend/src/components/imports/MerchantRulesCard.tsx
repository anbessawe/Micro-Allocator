import { useState, type FormEvent } from "react";
import { ListPlus, Play, Plus, RefreshCw, Trash2, TriangleAlert } from "lucide-react";
import { toast } from "sonner";

import { EmptyState, ErrorState, LoadingState } from "@/components/common/States";
import { Field } from "@/components/forms/Field";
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
import { isIntegerInRange, safeErrorMessage } from "@/lib/format";
import { useAsyncData } from "@/lib/hooks";
import { cn } from "@/lib/utils";
import type { Category, MerchantRule, RerunRuleEngineResult } from "@/types";

/**
 * Merchant → category rule management (§8.1): map description patterns to
 * categories when the bank provides no category. Higher priority wins;
 * patterns are matched case-insensitively as substrings. Extracted verbatim
 * from `BankImportCard.tsx` for the §12.2 Imports hub's rules tab (the card
 * it came from is deleted; the hub's Rules tab is its only consumer).
 */
export function MerchantRulesCard({ categories }: { categories: Category[] }) {
  const rules = useAsyncData(() => api.get<MerchantRule[]>("/api/imports/rules"), []);
  const [pattern, setPattern] = useState("");
  const [category, setCategory] = useState("");
  const [priority, setPriority] = useState("0");
  const [addError, setAddError] = useState<string | null>(null);
  const [addBusy, setAddBusy] = useState(false);
  const [deleteBusyIds, setDeleteBusyIds] = useState<number[]>([]);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const [rerunBusy, setRerunBusy] = useState(false);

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

  /**
   * §12.7z: re-apply the rule engine to every already-imported row
   * (POST /api/imports/rules/rerun). Rows that landed in a fallback
   * catchall (Other Expenses/Uncategorized) or whose category was deleted
   * are re-tagged; deliberate categories are kept.
   */
  async function rerunRules() {
    setRerunBusy(true);
    try {
      const result = await api.post<RerunRuleEngineResult>(
        "/api/imports/rules/rerun",
      );
      toast.success(result.message);
      rules.reload();
    } catch (err) {
      toast.error(safeErrorMessage(err));
    } finally {
      setRerunBusy(false);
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
            case-insensitively as substrings. "Re-run rules" re-applies the
            engine to existing transactions — rows in a fallback catchall
            get re-categorized; deliberate categories are kept.
          </CardDescription>
        </div>
        <div className="flex items-center gap-2">
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => void rerunRules()}
            disabled={rerunBusy}
            title="Re-apply every merchant rule to existing transactions"
          >
            <Play className={cn("size-3.5", rerunBusy && "animate-pulse")} />
            {rerunBusy ? "Re-running…" : "Re-run rules"}
          </Button>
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
        </div>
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