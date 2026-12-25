import { useState } from "react";
import { Bot, TriangleAlert } from "lucide-react";

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { safeErrorMessage } from "@/lib/format";
import type { AiCategorySuggestion } from "@/types";

export interface ProcessedSuggestionsPanelProps {
  /** The validated proposals the process response carried (empty on a
   *  fail-safe error or ``enrich=false``). */
  suggestions: AiCategorySuggestion[];
  /** The backend's fail-safe error string ("" when the gate succeeded). */
  suggestError: string;
  /** Disables every control while a parent action is in flight. */
  busy?: boolean;
  /** Seed one accepted proposal (category + rule). The parent re-processes
   *  after the accept so the plan reflects the new rule. A thrown rejection
   *  renders the inline destructive alert. */
  onAccept: (suggestion: AiCategorySuggestion) => Promise<void>;
}

/**
 * §12.7zv: the post-process "AI category suggestions" panel — the Enrich
 * half of the processed review. The process response already carries the
 * validated proposals (the same gate the rules-suggest endpoint runs), so
 * this panel only renders + accepts them: no "Ask the AI" round-trip (the
 * ask folded into "Send to Processing"). Accepting seeds the proposal's
 * category + merchant rule and the parent re-processes so the plan reflects
 * the new rule. A callback rejection renders as an inline destructive alert;
 * the fail-safe error string renders inline (an empty suggestion list is a
 * valid answer, not an error).
 */
export function ProcessedSuggestionsPanel({
  suggestions,
  suggestError,
  busy = false,
  onAccept,
}: ProcessedSuggestionsPanelProps) {
  const [actionError, setActionError] = useState<string | null>(null);
  const [busyAction, setBusyAction] = useState<string | null>(null);

  async function runAccept(actionKey: string, action: () => Promise<void>) {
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

  return (
    <div className="space-y-3 rounded-lg border border-dashed p-3">
      {actionError !== null && (
        <Alert variant="destructive">
          <TriangleAlert className="size-4" />
          <AlertTitle>Category decision failed</AlertTitle>
          <AlertDescription>{actionError}</AlertDescription>
        </Alert>
      )}
      <div className="space-y-1">
        <div className="flex items-center gap-2 text-sm font-medium">
          <Bot className="size-4" />
          AI category suggestions
        </div>
        <p className="text-xs text-muted-foreground">
          Proposed pairings for the rows no rule, alias or bank label claimed.
          Accept a proposal to seed its category + merchant rule — the plan
          refreshes with the new rule applied.
        </p>
      </div>
      {suggestError !== "" && (
        <p className="text-xs text-muted-foreground">{suggestError}</p>
      )}
      {suggestions.length === 0 && suggestError === "" && (
        <p className="text-xs text-muted-foreground">
          The AI found no unruled families worth proposing — use the manual
          create/map decisions.
        </p>
      )}
      <div className="space-y-3">
        {suggestions.map((suggestion) => {
          const key = `${suggestion.pattern} ${suggestion.category}`;
          const createDisabled = busy || busyAction === `accept:${key}`;
          return (
            <div
              key={key}
              className="space-y-2 rounded-md border bg-muted/30 p-2"
            >
              <div className="space-y-0.5">
                <p className="text-sm font-medium">
                  "{suggestion.pattern}" → {suggestion.category} ·{" "}
                  {suggestion.is_income ? "income" : "payment"}
                  {suggestion.create_category && " (new category)"}
                </p>
                {suggestion.examples.length > 0 && (
                  <ul className="space-y-0.5 text-xs text-muted-foreground">
                    {suggestion.examples.map((example) => (
                      <li key={example} className="truncate">
                        {example}
                      </li>
                      // The backend de-duplicates the examples per proposal,
                      // so the pattern/category key plus one example is the
                      // stable identity.
                    ))}
                  </ul>
                )}
                {suggestion.reason !== "" && (
                  <p className="text-xs italic text-muted-foreground">
                    {suggestion.reason}
                  </p>
                )}
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <Button
                  type="button"
                  size="sm"
                  disabled={createDisabled}
                  onClick={() =>
                    void runAccept(`accept:${key}`, () => onAccept(suggestion))
                  }
                >
                  {busyAction === `accept:${key}` ? "Accepting…" : "Accept"}
                </Button>
                <span className="text-xs text-muted-foreground">
                  Seeds a merchant rule for these rows
                  {suggestion.create_category
                    ? " and creates the category"
                    : ""}
                  .
                </span>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}