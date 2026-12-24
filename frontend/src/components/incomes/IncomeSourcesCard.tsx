import { useState, type FormEvent } from "react";
import { ListPlus, Link2, Trash2 } from "lucide-react";
import { toast } from "sonner";

import { EmptyState, ErrorState, LoadingState } from "@/components/common/States";
import { Field } from "@/components/forms/Field";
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
import { formatMoney, safeErrorMessage } from "@/lib/format";
import { useAsyncData } from "@/lib/hooks";
import {
  INCOME_SOURCE_KIND_ORDER,
  groupSourcesByKind,
  incomeSourceKindLabel,
} from "@/lib/incomes";
import type {
  AllocationVocabularyResponse,
  IncomeSource,
  IncomeSourceBindResponse,
  IncomeSourceSuggestion,
  IncomeSourceSuggestionsResponse,
  IncomeSourcesResponse,
} from "@/types";

/**
 * S4 income sources + allocation vocabulary editors (§5.1/R2): the
 * "where money came from" axis (employer/client/person) and the editable
 * allocation names the gross-to-net slices reference (D12). Both follow
 * the existing alias/rule CRUD UX pattern.
 */

export function IncomeSourcesCard() {
  const sources = useAsyncData<IncomeSourcesResponse>(
    () => api.get<IncomeSourcesResponse>("/api/incomes/sources"),
    [],
  );
  /** §12.7zk: the unassigned-income source proposals (the "detect the
   *  income source" surface — one accept per proposal, create-or-bind). */
  const suggestions = useAsyncData<IncomeSourceSuggestionsResponse>(
    () => api.get<IncomeSourceSuggestionsResponse>("/api/incomes/sources/suggestions"),
    [],
  );
  const [name, setName] = useState("");
  const [kind, setKind] = useState<string>("w2_employer");
  const [notes, setNotes] = useState("");
  const [addBusy, setAddBusy] = useState(false);
  const [addError, setAddError] = useState<string | null>(null);
  const [busyIds, setBusyIds] = useState<number[]>([]);
  /** "Income from where" wiring: bind unbound income rows to a source. */
  const [bindSourceId, setBindSourceId] = useState("");
  const [bindFilter, setBindFilter] = useState("");
  const [bindBusy, setBindBusy] = useState(false);
  /** The proposal families currently being accepted (per-proposal busy). */
  const [accepting, setAccepting] = useState<string[]>([]);

  async function addSource(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const trimmed = name.trim();
    if (!trimmed) {
      setAddError("Source name is required.");
      return;
    }
    setAddBusy(true);
    setAddError(null);
    try {
      await api.post<IncomeSource>("/api/incomes/sources", {
        name: trimmed,
        kind,
        notes: notes.trim(),
      });
      toast.success(`Income source "${trimmed}" added`);
      setName("");
      setNotes("");
      sources.reload();
      suggestions.reload();
    } catch (err) {
      setAddError(safeErrorMessage(err));
    } finally {
      setAddBusy(false);
    }
  }

  async function deleteSource(id: number) {
    setBusyIds((prev) => [...prev, id]);
    try {
      await api.delete<void>(`/api/incomes/sources/${id}`);
      toast.success("Income source deleted");
      sources.reload();
      suggestions.reload();
    } catch (err) {
      toast.error(safeErrorMessage(err));
    } finally {
      setBusyIds((prev) => prev.filter((item) => item !== id));
    }
  }

  async function bindUnboundIncome() {
    if (bindSourceId === "") {
      toast.error("Pick a source to bind unbound income to.");
      return;
    }
    setBindBusy(true);
    try {
      const result = await api.put<IncomeSourceBindResponse>(
        `/api/incomes/sources/${bindSourceId}/bind`,
        {
          description_contains: bindFilter.trim() === "" ? null : bindFilter,
        },
      );
      toast.success(result.message);
      sources.reload();
      suggestions.reload();
    } catch (err) {
      toast.error(safeErrorMessage(err));
    } finally {
      setBindBusy(false);
    }
  }

  /**
   * Accept one proposal (§12.7zk): create the source when its name is
   * new (409 = it already exists, then re-fetch the id), then bind the
   * family's rows with the proposal's needle. One accept = one POST +
   * one PUT; the lists reload after so the accepted family disappears.
   */
  async function acceptSuggestion(proposal: IncomeSourceSuggestion) {
    const key = proposal.name;
    setAccepting((prev) => [...prev, key]);
    try {
      let sourceId = proposal.existing_source_id;
      if (sourceId === null) {
        try {
          const created = await api.post<IncomeSource>("/api/incomes/sources", {
            name: proposal.name,
            kind: proposal.kind,
            notes: "",
          });
          sourceId = created.id;
        } catch (err) {
          // A duplicate name (409) means the source exists — re-fetch
          // the list and take the matching id (case-insensitive).
          const current = await api.get<IncomeSourcesResponse>(
            "/api/incomes/sources",
          );
          const match = current.sources.find(
            (source) =>
              source.name.trim().toLowerCase() === proposal.name.toLowerCase(),
          );
          if (match === undefined) {
            throw err;
          }
          sourceId = match.id;
        }
      }
      const needle = proposal.bind_needles[0];
      const bound = await api.put<IncomeSourceBindResponse>(
        `/api/incomes/sources/${sourceId}/bind`,
        { description_contains: needle },
      );
      toast.success(
        `${proposal.name} created and ${bound.bound} transaction${
          bound.bound === 1 ? "" : "s"
        } bound`,
      );
      sources.reload();
      suggestions.reload();
    } catch (err) {
      toast.error(safeErrorMessage(err));
    } finally {
      setAccepting((prev) => prev.filter((item) => item !== key));
    }
  }

  const data = sources.data;
  const groups = data ? groupSourcesByKind(data.sources) : [];

  return (
    <Card>
      <CardHeader>
        <CardTitle>Income sources</CardTitle>
        <CardDescription>
          Where your income comes from — employers, clients, people. The
          waterfall groups deposits by source; a W-2 employer can carry
          the gross baseline later (D5).
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-5">
        {sources.loading && !data && (
          <LoadingState label="Loading income sources…" />
        )}
        {sources.error && !data && (
          <ErrorState message={sources.error} onRetry={sources.reload} />
        )}
        {data && data.sources.length === 0 && (
          <EmptyState
            title="No income sources yet"
            description="Add an employer or client below, then bind income transactions to it (the waterfall groups deposits by source)."
          />
        )}
        {groups.length > 0 && (
          <div className="space-y-4">
            {groups.map((group) => (
              <div key={group.kind} className="space-y-2">
                <p className="text-xs font-medium uppercase tracking-wide text-muted-foreground">
                  {group.label}
                </p>
                <ul className="space-y-2">
                  {group.sources.map((source) => (
                    <li
                      key={source.id}
                      className="flex flex-wrap items-center justify-between gap-2 rounded-lg border bg-muted/30 p-2"
                    >
                      <div className="min-w-0 space-y-0.5">
                        <p className="truncate text-sm font-medium">
                          {source.name}
                        </p>
                        {source.notes !== "" && (
                          <p className="truncate text-xs text-muted-foreground">
                            {source.notes}
                          </p>
                        )}
                      </div>
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        className="text-destructive hover:text-destructive"
                        onClick={() => void deleteSource(source.id)}
                        disabled={busyIds.includes(source.id)}
                      >
                        <Trash2 className="size-3.5" />
                        {busyIds.includes(source.id) ? "Deleting…" : "Delete"}
                      </Button>
                    </li>
                  ))}
                </ul>
              </div>
            ))}
          </div>
        )}

        {suggestions.data && suggestions.data.suggestions.length > 0 && (
          <div className="space-y-2 border-t pt-4">
            <p className="text-xs font-medium uppercase tracking-wide text-muted-foreground">
              Suggested sources for unassigned income
            </p>
            <p className="text-xs text-muted-foreground">
              {suggestions.data.suggestions.length} family
              {suggestions.data.suggestions.length === 1 ? "" : "ies"} of
              unbound income rows the app could not attribute. Accept one to
              create the source and bind its rows.
            </p>
            <ul className="space-y-2">
              {suggestions.data.suggestions.map((proposal) => {
                const busy = accepting.includes(proposal.name);
                const existing = proposal.existing_source_id !== null;
                return (
                  <li
                    key={proposal.name}
                    className="flex flex-wrap items-center justify-between gap-2 rounded-lg border bg-muted/30 p-2"
                  >
                    <div className="min-w-0 space-y-0.5">
                      <p className="flex flex-wrap items-center gap-2 text-sm font-medium">
                        {proposal.name}
                        <Badge variant="secondary">
                          {incomeSourceKindLabel(proposal.kind)}
                        </Badge>
                        <span className="text-xs font-normal text-muted-foreground">
                          {proposal.row_count} row
                          {proposal.row_count === 1 ? "" : "s"} ·{" "}
                          {formatMoney(proposal.amount)}
                          {existing && " · source exists"}
                        </span>
                      </p>
                      {proposal.examples.length > 0 && (
                        <p className="truncate text-xs text-muted-foreground">
                          e.g. {proposal.examples.join(" · ")}
                        </p>
                      )}
                    </div>
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      disabled={busy}
                      onClick={() => void acceptSuggestion(proposal)}
                    >
                      <Link2 className="size-3.5" />
                      {busy ? "Accepting…" : "Accept & bind"}
                    </Button>
                  </li>
                );
              })}
            </ul>
            {suggestions.error && (
              <p className="text-xs text-muted-foreground" role="alert">
                Could not load the suggestions ({suggestions.error}).
              </p>
            )}
          </div>
        )}

        {data && data.sources.length > 0 && (
          <div className="space-y-2 border-t pt-4">
            <p className="text-xs font-medium uppercase tracking-wide text-muted-foreground">
              Bind unbound income
            </p>
            <div className="flex flex-wrap items-center gap-2">
              <Select value={bindSourceId} onValueChange={setBindSourceId}>
                <SelectTrigger className="w-56" aria-label="Income source to bind to">
                  <SelectValue placeholder="Bind to source…" />
                </SelectTrigger>
                <SelectContent>
                  {data.sources.map((source) => (
                    <SelectItem key={source.id} value={String(source.id)}>
                      {source.name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              <Input
                type="text"
                value={bindFilter}
                onChange={(event) => setBindFilter(event.target.value)}
                disabled={bindBusy}
                placeholder="Description contains (optional)"
                aria-label="Only bind rows whose description contains this text"
                className="w-64"
              />
              <Button
                type="button"
                size="sm"
                variant="outline"
                disabled={bindBusy || bindSourceId === ""}
                onClick={() => void bindUnboundIncome()}
              >
                {bindBusy ? "Binding…" : "Bind unbound income"}
              </Button>
            </div>
            {bindFilter.trim() !== "" && (
              <p className="text-xs text-muted-foreground">
                Only rows whose description contains "{bindFilter.trim()}" bind;
                leave blank to bind every unbound income row.
              </p>
            )}
          </div>
        )}

        {addError && (
          <p className="text-sm text-destructive" role="alert">
            {addError}
          </p>
        )}

        <form className="space-y-3" onSubmit={(event) => void addSource(event)}>
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Source name">
              <Input
                value={name}
                onChange={(event) => setName(event.target.value)}
                placeholder="ACME Corp"
                maxLength={120}
                aria-label="Source name"
              />
            </Field>
            <Field label="Kind">
              <Select value={kind} onValueChange={setKind}>
                <SelectTrigger aria-label="Source kind">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {INCOME_SOURCE_KIND_ORDER.map((sourceKind) => (
                    <SelectItem key={sourceKind} value={sourceKind}>
                      {incomeSourceKindLabel(sourceKind)}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </Field>
          </div>
          <Field label="Notes (optional)">
            <Input
              value={notes}
              onChange={(event) => setNotes(event.target.value)}
              placeholder="Primary employer"
              maxLength={2000}
              aria-label="Source notes"
            />
          </Field>
          <Button type="submit" disabled={addBusy}>
            <ListPlus className="size-3.5" />
            {addBusy ? "Adding…" : "Add source"}
          </Button>
        </form>
      </CardContent>
    </Card>
  );
}

export function AllocationVocabularyCard() {
  const vocabulary = useAsyncData<AllocationVocabularyResponse>(
    () => api.get<AllocationVocabularyResponse>("/api/incomes/allocations"),
    [],
  );
  const [name, setName] = useState("");
  const [addBusy, setAddBusy] = useState(false);
  const [addError, setAddError] = useState<string | null>(null);
  const [busyNames, setBusyNames] = useState<string[]>([]);

  async function addAllocation(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const trimmed = name.trim();
    if (!trimmed) {
      setAddError("Allocation name is required.");
      return;
    }
    setAddBusy(true);
    setAddError(null);
    try {
      await api.post<AllocationVocabularyResponse>("/api/incomes/allocations", {
        allocation: trimmed,
      });
      toast.success(`Allocation "${trimmed}" added`);
      setName("");
      vocabulary.reload();
    } catch (err) {
      setAddError(safeErrorMessage(err));
    } finally {
      setAddBusy(false);
    }
  }

  async function removeAllocation(value: string) {
    setBusyNames((prev) => [...prev, value]);
    try {
      await api.delete<AllocationVocabularyResponse>(
        `/api/incomes/allocations/${encodeURIComponent(value)}`,
      );
      toast.success(`Allocation "${value}" removed`);
      vocabulary.reload();
    } catch (err) {
      toast.error(safeErrorMessage(err));
    } finally {
      setBusyNames((prev) => prev.filter((item) => item !== value));
    }
  }

  const data = vocabulary.data;

  return (
    <Card>
      <CardHeader>
        <CardTitle>Allocation vocabulary</CardTitle>
        <CardDescription>
          The names income transactions can split into — 401k, healthcare,
          deferred comp, garnishment, taxes (D12). Editable at runtime; the
          waterfall groups slices by these names.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-5">
        {vocabulary.loading && !data && (
          <LoadingState label="Loading the allocation vocabulary…" />
        )}
        {vocabulary.error && !data && (
          <ErrorState message={vocabulary.error} onRetry={vocabulary.reload} />
        )}
        {data && data.allocations.length === 0 && (
          <EmptyState
            title="No allocations yet"
            description="Add allocation names below, then attach slices (e.g. 401k, Taxes) to income transactions."
          />
        )}
        {data && data.allocations.length > 0 && (
          <ul className="flex flex-wrap gap-2">
            {data.allocations.map((value) => (
              <li key={value}>
                <Badge variant="secondary" className="gap-1.5 py-1.5 pl-2.5 pr-1.5">
                  {value}
                  <button
                    type="button"
                    aria-label={`Remove ${value}`}
                    className="rounded-full p-0.5 hover:bg-muted"
                    onClick={() => void removeAllocation(value)}
                    disabled={busyNames.includes(value)}
                  >
                    <Trash2 className="size-3" />
                  </button>
                </Badge>
              </li>
            ))}
          </ul>
        )}

        {addError && (
          <p className="text-sm text-destructive" role="alert">
            {addError}
          </p>
        )}

        <form className="space-y-3" onSubmit={(event) => void addAllocation(event)}>
          <Field label="Allocation name">
            <Input
              value={name}
              onChange={(event) => setName(event.target.value)}
              placeholder="Bonus Withholding"
              maxLength={80}
              aria-label="Allocation name"
            />
          </Field>
          <Button type="submit" disabled={addBusy}>
            <ListPlus className="size-3.5" />
            {addBusy ? "Adding…" : "Add allocation"}
          </Button>
        </form>
      </CardContent>
    </Card>
  );
}