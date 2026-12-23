import { useState } from "react";
import { Bot, TriangleAlert } from "lucide-react";

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { safeErrorMessage } from "@/lib/format";
import type { AiCategorySuggestion } from "@/types";

export interface AiCategorySuggestionsCardProps {
  /** Ask the AI for category + rule proposals for the unruled rows.
   *  ``error`` is the backend's fail-safe string (shown inline); a thrown
   *  rejection renders the inline destructive alert. */
  onSuggest: () => Promise<{ suggestions: AiCategorySuggestion[]; error: string }>;
  /** Seed one accepted proposal (category + rule). A thrown rejection
   *  renders the inline destructive alert. */
  onAcceptSuggestion?: (suggestion: AiCategorySuggestion) => Promise<void>;
  /** Disables every control while a parent action is in flight. */
  busy?: boolean;
}

/**
 * §12.7y-next: the reusable "AI category suggestions" card — extracted
 * from ``CategoryMappingPanel`` so BOTH import pipelines can offer it (the
 * CSV path mounts it through the panel; the statements path mounts it
 * directly in ``DocumentImportItem``, §12.7zh-next). Owns its own ask/
 * accept state; callback rejections render as an inline destructive alert.
 */
export function AiCategorySuggestionsCard({
  onSuggest,
  onAcceptSuggestion,
  busy = false,
}: AiCategorySuggestionsCardProps) {
  /** The AI's validated proposals (null = not asked yet). */
  const [suggestions, setSuggestions] = useState<AiCategorySuggestion[] | null>(
    null,
  );
  /** The fail-safe error string from the last suggest call (null = clean). */
  const [suggestError, setSuggestError] = useState<string | null>(null);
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

  /** Ask the AI for the unruled-row proposals; the fail-safe error string
   *  renders inline (an empty suggestion list is a valid answer, not an
   *  error). A thrown rejection becomes the inline destructive alert. */
  async function runSuggest() {
    setBusyAction("suggest");
    setActionError(null);
    setSuggestError(null);
    try {
      const result = await onSuggest();
      setSuggestions(result.suggestions);
      if (result.error !== "") {
        setSuggestError(result.error);
      }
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
          Rows no rule, alias or bank label claimed yet. Ask the AI to
          propose a category + merchant rule for them — approve a
          proposal to seed it, or dismiss the card and use the manual
          create/map path.
        </p>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <Button
          type="button"
          size="sm"
          variant="outline"
          disabled={busy || busyAction === "suggest"}
          onClick={() => void runSuggest()}
        >
          {busyAction === "suggest" ? "Asking the AI…" : "Ask the AI"}
        </Button>
        {suggestError !== null && (
          <span className="text-xs text-muted-foreground">
            {suggestError}
          </span>
        )}
      </div>
      {suggestions !== null && suggestions.length === 0 && (
        <p className="text-xs text-muted-foreground">
          The AI found no unruled families worth proposing — use the manual
          create/map decisions.
        </p>
      )}
      <div className="space-y-3">
        {(suggestions ?? []).map((suggestion) => {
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
                    void runAction(`accept:${key}`, () =>
                      onAcceptSuggestion !== undefined
                        ? onAcceptSuggestion(suggestion)
                        : Promise.resolve(),
                    )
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