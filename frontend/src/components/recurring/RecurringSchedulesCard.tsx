import { useEffect, useState, type FormEvent } from "react";
import { CalendarClock, Plus, RefreshCw, Sparkles, Trash2 } from "lucide-react";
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
import { Textarea } from "@/components/ui/textarea";
import { api } from "@/lib/api";
import {
  CADENCE_LABELS,
  CADENCE_VALUES,
  formatMoney,
  isCadenceValue,
  isIntegerInRange,
  isIsoDateString,
  safeErrorMessage,
  todayIsoDate,
  validatePositiveAmount,
} from "@/lib/format";
import { useAsyncData } from "@/lib/hooks";
import { recurringSuggestionEvidence, suggestionToCreatePayload } from "@/lib/recurring";
import { accountDisplayName } from "@/lib/accounts";
import type {
  AccountsResponse,
  RecurringEntry,
  RecurringSuggestion,
  RecurringSuggestionsResponse,
} from "@/types";

export interface RecurringDraft {
  description: string;
  category: string;
  amount: string;
  start_date: string;
  duration_months: string;
  cadence: string;
  notes: string;
  /** S3: account binding ("unbound" = null); optional so fixtures stay safe. */
  account_id?: string;
}

function draftFromEntry(entry: RecurringEntry): RecurringDraft {
  return {
    description: entry.description,
    category: entry.category,
    amount: entry.amount,
    start_date: entry.start_date,
    duration_months: String(entry.duration_months),
    cadence: entry.cadence,
    notes: entry.notes,
    account_id: entry.account_id == null ? "unbound" : String(entry.account_id),
  };
}

export function validateRecurringDraft(
  draft: RecurringDraft,
  categoryOptions: string[],
): string | null {
  if (!draft.description.trim()) return "Description is required.";
  if (!categoryOptions.includes(draft.category)) {
    return "Select a valid category.";
  }
  if (validatePositiveAmount(draft.amount) === null) {
    return "Amount must be positive with up to 2 decimals.";
  }
  if (!isIsoDateString(draft.start_date)) {
    return "Start date must be a valid YYYY-MM-DD date.";
  }
  if (!isIntegerInRange(draft.duration_months, 0, 600)) {
    return "Duration must be 0 (ongoing) or a whole number of months up to 600.";
  }
  if (!isCadenceValue(draft.cadence)) {
    return "Cadence must be monthly, quarterly, annual or one-time.";
  }
  if (draft.notes.length > 2000) {
    return "Notes must be 2000 characters or fewer.";
  }
  return null;
}

function emptyDraft(categoryOptions: string[]): RecurringDraft {
  return {
    description: "",
    category: categoryOptions[0] ?? "",
    amount: "",
    start_date: todayIsoDate(),
    duration_months: "0",
    cadence: "monthly",
    notes: "",
    account_id: "unbound",
  };
}

/** The ``account_id`` payload value for a draft ("unbound" → null). */
function draftAccountId(draft: RecurringDraft): number | null {
  if (draft.account_id === undefined || draft.account_id === "unbound") {
    return null;
  }
  return Number(draft.account_id);
}

export function RecurringSchedulesCard({
  kind,
  categoryOptions,
  onChanged,
}: {
  kind: "income" | "payment";
  categoryOptions: string[];
  onChanged?: () => void;
}) {
  const label = kind === "income" ? "income" : "payment";

  function suggestionKey(suggestion: RecurringSuggestion): string {
    return `${suggestion.kind}|${suggestion.description}|${suggestion.category}|${suggestion.amount}`;
  }

  const state = useAsyncData(
    () => api.get<RecurringEntry[]>(`/api/tracker/recurring?kind=${kind}`),
    [kind],
  );
  const [drafts, setDrafts] = useState<Record<number, RecurringDraft>>({});
  const [rowErrors, setRowErrors] = useState<Record<number, string>>({});
  const [busyIds, setBusyIds] = useState<number[]>([]);
  const [newEntry, setNewEntry] = useState<RecurringDraft>(() =>
    emptyDraft(categoryOptions),
  );
  const [createError, setCreateError] = useState<string | null>(null);
  const [createBusy, setCreateBusy] = useState(false);
  const accounts = useAsyncData<AccountsResponse>(
    () => api.get<AccountsResponse>("/api/accounts"),
    [],
  );
  const suggestions = useAsyncData(
    () =>
      api.get<RecurringSuggestionsResponse>(
        `/api/tracker/recurring/suggestions?kind=${kind}`,
      ),
    [kind],
  );
  const [addedSuggestionKeys, setAddedSuggestionKeys] = useState<string[]>([]);
  const [suggestionErrors, setSuggestionErrors] = useState<Record<string, string>>({});
  const [suggestionBusy, setSuggestionBusy] = useState<string | null>(null);

  useEffect(() => {
    if (!state.data) return;
    const next: Record<number, RecurringDraft> = {};
    for (const entry of state.data) {
      next[entry.id] = draftFromEntry(entry);
    }
    setDrafts(next);
    setRowErrors({});
  }, [state.data]);

  useEffect(() => {
    if (!newEntry.category && categoryOptions.length > 0) {
      setNewEntry((prev) => ({ ...prev, category: categoryOptions[0] }));
    }
  }, [categoryOptions, newEntry.category]);

  function updateDraft(entryId: number, patch: Partial<RecurringDraft>) {
    setDrafts((prev) => {
      const current = prev[entryId];
      if (!current) return prev;
      return { ...prev, [entryId]: { ...current, ...patch } };
    });
  }

  async function saveEntry(entryId: number) {
    const draft = drafts[entryId];
    if (!draft) return;
    const validation = validateRecurringDraft(draft, categoryOptions);
    if (validation) {
      setRowErrors((prev) => ({ ...prev, [entryId]: validation }));
      return;
    }
    setBusyIds((prev) => [...prev, entryId]);
    setRowErrors((prev) => {
      const next = { ...prev };
      delete next[entryId];
      return next;
    });
    try {
      await api.put(`/api/tracker/recurring/${entryId}`, {
        description: draft.description.trim(),
        category: draft.category,
        amount: draft.amount.trim(),
        start_date: draft.start_date.trim(),
        duration_months: Number.parseInt(draft.duration_months, 10),
        cadence: draft.cadence,
        notes: draft.notes.trim(),
        account_id: draftAccountId(draft),
      });
      toast.success(`Recurring ${label} updated`);
      state.reload();
      onChanged?.();
    } catch (err) {
      setRowErrors((prev) => ({
        ...prev,
        [entryId]: safeErrorMessage(err),
      }));
    } finally {
      setBusyIds((prev) => prev.filter((id) => id !== entryId));
    }
  }

  async function deleteEntry(entryId: number) {
    if (!window.confirm(`Delete this recurring ${label} schedule?`)) return;
    setBusyIds((prev) => [...prev, entryId]);
    try {
      await api.delete(`/api/tracker/recurring/${entryId}`);
      toast.success(`Recurring ${label} deleted`);
      state.reload();
      onChanged?.();
    } catch (err) {
      setRowErrors((prev) => ({
        ...prev,
        [entryId]: safeErrorMessage(err),
      }));
    } finally {
      setBusyIds((prev) => prev.filter((id) => id !== entryId));
    }
  }

  async function createEntry(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const validation = validateRecurringDraft(newEntry, categoryOptions);
    if (validation) {
      setCreateError(validation);
      return;
    }
    setCreateBusy(true);
    setCreateError(null);
    try {
      await api.post<RecurringEntry>("/api/tracker/recurring", {
        kind,
        description: newEntry.description.trim(),
        category: newEntry.category,
        amount: newEntry.amount.trim(),
        start_date: newEntry.start_date.trim(),
        duration_months: Number.parseInt(newEntry.duration_months, 10),
        cadence: newEntry.cadence,
        notes: newEntry.notes.trim(),
        account_id: draftAccountId(newEntry),
      });
      toast.success(`Recurring ${label} added`);
      setNewEntry(emptyDraft(categoryOptions));
      state.reload();
      onChanged?.();
    } catch (err) {
      setCreateError(safeErrorMessage(err));
    } finally {
      setCreateBusy(false);
    }
  }

  const entries = state.data ?? [];
  const suggestedRows = suggestions.data?.suggestions ?? [];

  function suggestionAdded(key: string): boolean {
    return addedSuggestionKeys.includes(key);
  }

  async function addSuggestion(suggestion: RecurringSuggestion) {
    const key = suggestionKey(suggestion);
    setSuggestionBusy(key);
    setSuggestionErrors((prev) => {
      const next = { ...prev };
      delete next[key];
      return next;
    });
    try {
      await api.post<RecurringEntry>("/api/tracker/recurring", {
        ...suggestionToCreatePayload(suggestion),
        kind,
        account_id: null,
      });
      toast.success(`Suggested ${label} schedule added`);
      setAddedSuggestionKeys((prev) => [...prev, key]);
      state.reload();
      suggestions.reload();
      onChanged?.();
    } catch (err) {
      setSuggestionErrors((prev) => ({ ...prev, [key]: safeErrorMessage(err) }));
    } finally {
      setSuggestionBusy(null);
    }
  }

  return (
    <Card>
      <CardHeader className="flex-row items-start justify-between gap-3">
        <div className="space-y-1">
          <CardTitle className="flex items-center gap-2">
            <CalendarClock className="size-4" />
            Recurring {label} schedules
          </CardTitle>
          <CardDescription>
            Recurring {label} amounts with a start date, duration and cadence.
            Use duration <strong>0</strong> for an open-ended schedule;
            otherwise the schedule runs for that many forecast months.
          </CardDescription>
        </div>
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={state.reload}
          disabled={state.loading}
        >
          <RefreshCw className={state.loading ? "size-3.5 animate-spin" : "size-3.5"} />
          Refresh
        </Button>
      </CardHeader>
      <CardContent className="space-y-5">
        {categoryOptions.length === 0 && (
          <Alert variant="warning">
            <AlertTitle>No {label} categories available</AlertTitle>
            <AlertDescription>
              Seed the financial categories before creating recurring schedules.
            </AlertDescription>
          </Alert>
        )}

        {state.loading && !state.data && (
          <LoadingState label={`Loading recurring ${label} schedules…`} />
        )}
        {state.error && !state.data && (
          <ErrorState message={state.error} onRetry={state.reload} />
        )}
        {state.error && state.data && (
          <ErrorState message={state.error} onRetry={state.reload} />
        )}

        {!state.loading && state.data && entries.length === 0 && (
          <EmptyState
            title={`No recurring ${label} schedules yet`}
            description={`Add a schedule below to drive the ${label} forecast deterministically.`}
          />
        )}

        {suggestions.loading && !suggestions.data && (
          <LoadingState label={`Loading suggested ${label} schedules…`} />
        )}
        {suggestions.error && (
          <ErrorState message={suggestions.error} onRetry={suggestions.reload} />
        )}
        {!suggestions.loading && suggestions.data && suggestedRows.length > 0 && (
          <div className="space-y-3 rounded-lg border border-dashed p-3">
            <div className="flex items-center gap-2 text-sm font-medium">
              <Sparkles className="size-4" />
              Suggested {label} schedules
            </div>
            <p className="text-xs text-muted-foreground">
              Detected from {label} transactions repeating monthly in the recent
              history. Add one to seed the schedule without typing it.
            </p>
            <ul className="space-y-2">
              {suggestedRows.map((suggestion) => {
                const key = suggestionKey(suggestion);
                const busy = suggestionBusy === key;
                const error = suggestionErrors[key];
                const scheduled = suggestion.existing || suggestionAdded(key);
                return (
                  <li
                    key={key}
                    className="flex flex-wrap items-center justify-between gap-2 rounded-md border bg-muted/30 px-3 py-2"
                  >
                    <div className="min-w-0 space-y-0.5">
                      <p className="truncate text-sm font-medium">
                        {suggestion.description}
                        <span className="ml-2 text-xs font-normal text-muted-foreground">
                          {suggestion.category}
                        </span>
                      </p>
                      <p className="text-xs text-muted-foreground">
                        {recurringSuggestionEvidence(suggestion, formatMoney)}
                      </p>
                      {error && (
                        <p className="text-xs text-destructive">{error}</p>
                      )}
                    </div>
                    {scheduled ? (
                      <span className="text-xs font-medium text-muted-foreground">
                        Already scheduled
                      </span>
                    ) : (
                      <Button
                        type="button"
                        size="sm"
                        onClick={() => void addSuggestion(suggestion)}
                        disabled={busy}
                        aria-label={`Add recurring ${label} schedule for ${suggestion.description}`}
                      >
                        <Plus className="size-3.5" />
                        {busy ? "Adding…" : "Add schedule"}
                      </Button>
                    )}
                  </li>
                );
              })}
            </ul>
          </div>
        )}

        {!suggestions.loading &&
          !suggestions.error &&
          suggestions.data &&
          suggestions.data.suggestions.length === 0 && (
            <p className="text-xs text-muted-foreground">
              No recurring {label} patterns detected yet. Add schedules manually
              below, or import transactions that repeat monthly.
            </p>
          )}

        {entries.map((entry, index) => {
          const draft = drafts[entry.id] ?? draftFromEntry(entry);
          const busy = busyIds.includes(entry.id);
          const error = rowErrors[entry.id];
          return (
            <div
              key={entry.id}
              className="space-y-3 rounded-lg border bg-muted/30 p-3"
            >
              <div className="flex items-center justify-between gap-2">
                <p className="text-sm font-medium">
                  Schedule {index + 1}
                  <span className="ml-2 text-xs font-normal text-muted-foreground">
                    {entry.description} · {entry.category}
                  </span>
                </p>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  className="text-destructive hover:text-destructive"
                  onClick={() => void deleteEntry(entry.id)}
                  disabled={busy}
                >
                  <Trash2 className="size-3.5" />
                  Delete
                </Button>
              </div>
              {error && (
                <Alert variant="destructive">
                  <AlertTitle>Could not update schedule</AlertTitle>
                  <AlertDescription>{error}</AlertDescription>
                </Alert>
              )}
              <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-7">
                <Field
                  label="Description"
                  htmlFor={`rec-${kind}-${entry.id}-desc`}
                  className="xl:col-span-2"
                >
                  <Input
                    id={`rec-${kind}-${entry.id}-desc`}
                    value={draft.description}
                    onChange={(event) =>
                      updateDraft(entry.id, { description: event.target.value })
                    }
                    disabled={busy}
                  />
                </Field>
                <Field
                  label="Category"
                  htmlFor={`rec-${kind}-${entry.id}-category`}
                >
                  <Select
                    value={draft.category}
                    onValueChange={(value) =>
                      updateDraft(entry.id, { category: value })
                    }
                    disabled={busy}
                  >
                    <SelectTrigger id={`rec-${kind}-${entry.id}-category`}>
                      <SelectValue placeholder="Category" />
                    </SelectTrigger>
                    <SelectContent>
                      {categoryOptions.map((option) => (
                        <SelectItem key={option} value={option}>
                          {option}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </Field>
                <Field
                  label="Monthly amount (USD)"
                  htmlFor={`rec-${kind}-${entry.id}-amount`}
                >
                  <Input
                    id={`rec-${kind}-${entry.id}-amount`}
                    inputMode="decimal"
                    value={draft.amount}
                    onChange={(event) =>
                      updateDraft(entry.id, { amount: event.target.value })
                    }
                    disabled={busy}
                  />
                </Field>
                <Field
                  label="Start date"
                  htmlFor={`rec-${kind}-${entry.id}-start`}
                >
                  <Input
                    id={`rec-${kind}-${entry.id}-start`}
                    type="date"
                    value={draft.start_date}
                    onChange={(event) =>
                      updateDraft(entry.id, { start_date: event.target.value })
                    }
                    disabled={busy}
                  />
                </Field>
                <Field
                  label="Duration (months)"
                  htmlFor={`rec-${kind}-${entry.id}-duration`}
                  hint="0 = ongoing"
                >
                  <Input
                    id={`rec-${kind}-${entry.id}-duration`}
                    inputMode="numeric"
                    value={draft.duration_months}
                    onChange={(event) =>
                      updateDraft(entry.id, {
                        duration_months: event.target.value,
                      })
                    }
                    disabled={busy}
                  />
                </Field>
                <Field
                  label="Cadence"
                  htmlFor={`rec-${kind}-${entry.id}-cadence`}
                  hint="How often it pays"
                >
                  <Select
                    value={draft.cadence}
                    onValueChange={(value) =>
                      updateDraft(entry.id, { cadence: value })
                    }
                    disabled={busy}
                  >
                    <SelectTrigger id={`rec-${kind}-${entry.id}-cadence`}>
                      <SelectValue placeholder="Cadence" />
                    </SelectTrigger>
                    <SelectContent>
                      {CADENCE_VALUES.map((value) => (
                        <SelectItem key={value} value={value}>
                          {CADENCE_LABELS[value]}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </Field>
                <Field
                  label="Notes"
                  htmlFor={`rec-${kind}-${entry.id}-notes`}
                  className="md:col-span-2 xl:col-span-6"
                >
                  <Textarea
                    id={`rec-${kind}-${entry.id}-notes`}
                    rows={2}
                    value={draft.notes}
                    onChange={(event) =>
                      updateDraft(entry.id, { notes: event.target.value })
                    }
                    disabled={busy}
                  />
                </Field>
                <Field
                  label="Account"
                  htmlFor={`rec-${kind}-${entry.id}-account`}
                  hint="Picking an account ASSIGNS it — the schedule reconciles against that account's transactions"
                  className="md:col-span-2 xl:col-span-2"
                >
                  <Select
                    value={draft.account_id ?? "unbound"}
                    onValueChange={(value) =>
                      updateDraft(entry.id, { account_id: value })
                    }
                    disabled={busy}
                  >
                    <SelectTrigger id={`rec-${kind}-${entry.id}-account`}>
                      <SelectValue placeholder="No account (assign later)" />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="unbound">No account (assign later)</SelectItem>
                      {(accounts.data?.accounts ?? []).map((account) => (
                        <SelectItem key={account.id} value={String(account.id)}>
                          {accountDisplayName(account)}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </Field>
              </div>
              <Button
                type="button"
                size="sm"
                onClick={() => void saveEntry(entry.id)}
                disabled={busy}
              >
                {busy ? "Saving…" : "Save schedule"}
              </Button>
            </div>
          );
        })}

        <form
          onSubmit={createEntry}
          className="space-y-3 rounded-lg border border-dashed p-3"
        >
          <div className="flex items-center gap-2 text-sm font-medium">
            <Plus className="size-4" />
            Add recurring {label} schedule
          </div>
          {createError && (
            <Alert variant="destructive">
              <AlertTitle>Could not add schedule</AlertTitle>
              <AlertDescription>{createError}</AlertDescription>
            </Alert>
          )}
          <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-7">
            <Field
              label="Description"
              htmlFor={`rec-${kind}-new-desc`}
              className="xl:col-span-2"
            >
              <Input
                id={`rec-${kind}-new-desc`}
                placeholder={kind === "income" ? "Salary" : "Mortgage"}
                value={newEntry.description}
                onChange={(event) =>
                  setNewEntry((prev) => ({
                    ...prev,
                    description: event.target.value,
                  }))
                }
                disabled={createBusy}
              />
            </Field>
            <Field label="Category" htmlFor={`rec-${kind}-new-category`}>
              <Select
                value={newEntry.category}
                onValueChange={(value) =>
                  setNewEntry((prev) => ({ ...prev, category: value }))
                }
                disabled={createBusy || categoryOptions.length === 0}
              >
                <SelectTrigger id={`rec-${kind}-new-category`}>
                  <SelectValue placeholder="Category" />
                </SelectTrigger>
                <SelectContent>
                  {categoryOptions.map((option) => (
                    <SelectItem key={option} value={option}>
                      {option}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </Field>
            <Field
              label="Monthly amount (USD)"
              htmlFor={`rec-${kind}-new-amount`}
            >
              <Input
                id={`rec-${kind}-new-amount`}
                inputMode="decimal"
                placeholder="1500.00"
                value={newEntry.amount}
                onChange={(event) =>
                  setNewEntry((prev) => ({
                    ...prev,
                    amount: event.target.value,
                  }))
                }
                disabled={createBusy}
              />
            </Field>
            <Field label="Start date" htmlFor={`rec-${kind}-new-start`}>
              <Input
                id={`rec-${kind}-new-start`}
                type="date"
                value={newEntry.start_date}
                onChange={(event) =>
                  setNewEntry((prev) => ({
                    ...prev,
                    start_date: event.target.value,
                  }))
                }
                disabled={createBusy}
              />
            </Field>
            <Field
              label="Duration (months)"
              htmlFor={`rec-${kind}-new-duration`}
              hint="0 = ongoing"
            >
              <Input
                id={`rec-${kind}-new-duration`}
                inputMode="numeric"
                value={newEntry.duration_months}
                onChange={(event) =>
                  setNewEntry((prev) => ({
                    ...prev,
                    duration_months: event.target.value,
                  }))
                }
                disabled={createBusy}
              />
            </Field>
            <Field
              label="Cadence"
              htmlFor={`rec-${kind}-new-cadence`}
              hint="How often it pays"
            >
              <Select
                value={newEntry.cadence}
                onValueChange={(value) =>
                  setNewEntry((prev) => ({ ...prev, cadence: value }))
                }
                disabled={createBusy}
              >
                <SelectTrigger id={`rec-${kind}-new-cadence`}>
                  <SelectValue placeholder="Cadence" />
                </SelectTrigger>
                <SelectContent>
                  {CADENCE_VALUES.map((value) => (
                    <SelectItem key={value} value={value}>
                      {CADENCE_LABELS[value]}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </Field>
            <Field
              label="Notes"
              htmlFor={`rec-${kind}-new-notes`}
              className="md:col-span-2 xl:col-span-4"
            >
              <Textarea
                id={`rec-${kind}-new-notes`}
                rows={2}
                value={newEntry.notes}
                onChange={(event) =>
                  setNewEntry((prev) => ({
                    ...prev,
                    notes: event.target.value,
                  }))
                }
                disabled={createBusy}
              />
            </Field>
            <Field
              label="Account"
              htmlFor={`rec-${kind}-new-account`}
              hint="Picking an account ASSIGNS it — the schedule reconciles against that account's transactions"
              className="md:col-span-2 xl:col-span-2"
            >
              <Select
                value={newEntry.account_id ?? "unbound"}
                onValueChange={(value) =>
                  setNewEntry((prev) => ({ ...prev, account_id: value }))
                }
                disabled={createBusy}
              >
                <SelectTrigger id={`rec-${kind}-new-account`}>
                  <SelectValue placeholder="No account (assign later)" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="unbound">No account (assign later)</SelectItem>
                  {(accounts.data?.accounts ?? []).map((account) => (
                    <SelectItem key={account.id} value={String(account.id)}>
                      {accountDisplayName(account)}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </Field>
          </div>
          <Button
            type="submit"
            size="sm"
            disabled={createBusy || categoryOptions.length === 0}
          >
            <Plus className="size-3.5" />
            {createBusy ? "Adding…" : `Add recurring ${label}`}
          </Button>
        </form>
      </CardContent>
    </Card>
  );
}
