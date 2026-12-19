import { useState, type FormEvent } from "react";
import { BookmarkPlus, Layers, Trash2 } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { cn } from "@/lib/utils";
import type { NamedScenario } from "@/lib/scenarios";

export interface ScenarioBarProps {
  items: NamedScenario[];
  loading: boolean;
  error: string | null;
  busy: boolean;
  activeId: number | null;
  /** Current card lever overrides captured when saving a scenario. */
  levers: Record<string, string> | null;
  onSave: (
    name: string,
    levers: Record<string, string> | null,
  ) => Promise<boolean>;
  onApply: (scenario: NamedScenario) => void;
  onDelete: (scenario: NamedScenario) => Promise<void>;
  onReload: () => void;
  /**
   * Overlay toggles: when provided, each scenario chip gets a secondary
   * button that toggles the scenario as a chart overlay (the card fetches
   * and plots the replayed curve). The readout shows the delta at horizon.
   */
  overlayKeys?: string[];
  onToggleOverlay?: (scenario: NamedScenario) => void;
  /** Delta-at-horizon readout per overlay key, e.g. "+$4,210". */
  overlayReadouts?: Record<string, string>;
}

/**
 * Save the current what-if as a named scenario and replay/delete saved ones.
 * One row above the chart; applying a scenario restores both the page's
 * scenario state and the card's category lever overrides.
 */
export function ScenarioBar({
  items,
  loading,
  error,
  busy,
  activeId,
  levers,
  onSave,
  onApply,
  onDelete,
  onReload,
  overlayKeys = [],
  onToggleOverlay,
  overlayReadouts = {},
}: ScenarioBarProps) {
  const [name, setName] = useState("");
  const [saving, setSaving] = useState(false);
  const [deleteTarget, setDeleteTarget] = useState<number | null>(null);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const trimmed = name.trim();
    if (!trimmed || saving || busy) return;
    setSaving(true);
    try {
      const saved = await onSave(trimmed, levers);
      if (saved) setName("");
    } finally {
      setSaving(false);
    }
  }

  async function handleDelete(scenario: NamedScenario) {
    if (deleteTarget !== scenario.id) {
      setDeleteTarget(scenario.id);
      return;
    }
    setDeleteTarget(null);
    await onDelete(scenario);
  }

  return (
    <div className="space-y-2 rounded-md border border-dashed p-3">
      <div className="flex flex-wrap items-end justify-between gap-2">
        <div>
          <p className="text-sm font-medium">Saved scenarios</p>
          <p className="text-xs text-muted-foreground">
            Save this what-if under a name, then click a chip to restore it.
            The scenario id is kept in the page URL.
          </p>
        </div>
        <form
          className="flex flex-wrap items-end gap-2"
          onSubmit={handleSubmit}
        >
          <div className="space-y-1">
            <Label htmlFor="scenario-name" className="text-xs">
              Scenario name
            </Label>
            <Input
              id="scenario-name"
              className="h-8 w-44"
              maxLength={80}
              placeholder="e.g. Raise, Layoff"
              value={name}
              onChange={(event) => setName(event.target.value)}
              disabled={busy || saving}
            />
          </div>
          <Button
            type="submit"
            size="sm"
            variant="outline"
            disabled={busy || saving || name.trim().length === 0}
          >
            <BookmarkPlus className="size-3.5" />
            {saving ? "Saving…" : "Save scenario"}
          </Button>
        </form>
      </div>

      {error ? (
        <p role="alert" className="flex flex-wrap items-center gap-2 text-sm text-destructive">
          Could not load saved scenarios: {error}
          <Button type="button" size="sm" variant="outline" onClick={onReload}>
            Retry
          </Button>
        </p>
      ) : null}

      {loading && items.length === 0 ? (
        <p className="text-xs text-muted-foreground">
          Loading saved scenarios…
        </p>
      ) : null}

      {!loading && !error && items.length === 0 ? (
        <p className="text-xs text-muted-foreground">
          No saved scenarios yet — drag the levers to a what-if and save it
          here.
        </p>
      ) : null}

      {items.length > 0 ? (
        <ul className="flex flex-wrap items-center gap-2" aria-label="Saved scenarios">
          {items.map((scenario) => {
            const active = scenario.id === activeId;
            const confirmingDelete = deleteTarget === scenario.id;
            const overlayKey = `scenario-${scenario.id}`;
            const overlaid = onToggleOverlay
              ? overlayKeys.includes(overlayKey)
              : false;
            const readout = overlayReadouts[overlayKey];
            return (
              <li key={scenario.id} className="flex items-center">
                <Button
                  type="button"
                  size="sm"
                  variant={active ? "default" : "outline"}
                  className="rounded-r-none"
                  aria-pressed={active}
                  aria-label={`Apply saved scenario ${scenario.name}`}
                  disabled={busy}
                  onClick={() => onApply(scenario)}
                >
                  {scenario.name}
                </Button>
                {onToggleOverlay ? (
                  <Button
                    type="button"
                    size="icon"
                    variant={overlaid ? "default" : "outline"}
                    className={cn("size-8 rounded-none border-l-0")}
                    aria-pressed={overlaid}
                    aria-label={
                      overlaid
                        ? `Remove ${scenario.name} from the chart`
                        : `Overlay ${scenario.name} on the chart`
                    }
                    title={
                      readout
                        ? `${scenario.name}: ${readout} at horizon vs saved`
                        : "Toggle this scenario as a chart overlay"
                    }
                    disabled={busy}
                    onClick={() => onToggleOverlay(scenario)}
                  >
                    <Layers className="size-3.5" />
                  </Button>
                ) : null}
                <Button
                  type="button"
                  size="icon"
                  variant={confirmingDelete ? "destructive" : "outline"}
                  className={cn("size-8 rounded-l-none border-l-0")}
                  aria-label={
                    confirmingDelete
                      ? `Confirm deleting scenario ${scenario.name}`
                      : `Delete scenario ${scenario.name}`
                  }
                  title={
                    confirmingDelete ? "Click again to delete" : "Delete scenario"
                  }
                  disabled={busy}
                  onClick={() => void handleDelete(scenario)}
                  onBlur={() =>
                    setDeleteTarget((current) =>
                      current === scenario.id ? null : current,
                    )
                  }
                >
                  <Trash2 className="size-3.5" />
                </Button>
              </li>
            );
          })}
        </ul>
      ) : null}
    </div>
  );
}
