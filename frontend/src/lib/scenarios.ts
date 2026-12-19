import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { toast } from "sonner";

import { api } from "@/lib/api";
import { formatSignedMoney, safeErrorMessage } from "@/lib/format";
import type { OverlayCurve } from "@/components/charts/ForecastPlaygroundCard";
import type {
  ScenarioOverlaySeries,
  ScenarioOverlays,
} from "@/types";

/** Sections whose forecast playgrounds can save named scenarios. */
export type ScenarioSection = "investments" | "incomes" | "payments" | "overall";

export const SCENARIO_SECTIONS: readonly ScenarioSection[] = [
  "investments",
  "incomes",
  "payments",
  "overall",
];

/** Payload format version stored inside ``NamedScenario.payload``. */
export const SCENARIO_PAYLOAD_VERSION = 1 as const;

/** A saved what-if scenario returned by ``/api/scenarios``. */
export interface NamedScenario {
  id: number;
  section: ScenarioSection;
  name: string;
  payload: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

/** Canonical stored payload: the section's scenario state plus card levers. */
export interface ScenarioPayload {
  version: typeof SCENARIO_PAYLOAD_VERSION;
  section: ScenarioSection;
  scenario: Record<string, unknown>;
  levers: Record<string, string>;
}

/** Parsed payload ready to apply to a section's playground. */
export interface ParsedScenarioPayload {
  scenario: Record<string, unknown>;
  levers: Record<string, string>;
}

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isStringRecord(value: unknown): value is Record<string, string> {
  return (
    isPlainObject(value) &&
    Object.values(value).every((item) => typeof item === "string")
  );
}

/**
 * Build the canonical payload stored for a named scenario.
 * Lever overrides collapse to ``{}`` when absent.
 */
export function buildScenarioPayload(
  section: ScenarioSection,
  scenario: Record<string, unknown>,
  levers: Record<string, string> | null,
): ScenarioPayload {
  const cleanLevers: Record<string, string> = {};
  if (levers) {
    for (const [category, amount] of Object.entries(levers)) {
      if (typeof amount === "string") cleanLevers[category] = amount;
    }
  }
  return {
    version: SCENARIO_PAYLOAD_VERSION,
    section,
    scenario: { ...scenario },
    levers: cleanLevers,
  };
}

/**
 * Validate a stored payload against the section being restored.
 * Returns null when the payload is malformed or belongs to another section.
 */
export function parseScenarioPayload(
  raw: unknown,
  section: ScenarioSection,
): ParsedScenarioPayload | null {
  if (!isPlainObject(raw)) return null;
  if (raw.version !== SCENARIO_PAYLOAD_VERSION) return null;
  if (raw.section !== section) return null;
  if (!isPlainObject(raw.scenario)) return null;
  const levers = raw.levers === undefined ? {} : raw.levers;
  if (!isStringRecord(levers)) return null;
  return { scenario: { ...raw.scenario }, levers: { ...levers } };
}

/** Parse the ``?scenario=<id>`` URL parameter; null when absent or invalid. */
export function scenarioIdFromParam(value: string | null): number | null {
  if (!value) return null;
  if (!/^[1-9]\d*$/.test(value)) return null;
  const parsed = Number.parseInt(value, 10);
  return Number.isSafeInteger(parsed) ? parsed : null;
}

/** Read a numeric field from a payload's scenario object as a string. */
export function scenarioString(
  scenario: Record<string, unknown>,
  key: string,
): string | null {
  const value = scenario[key];
  if (typeof value === "string") return value;
  if (typeof value === "number" && Number.isFinite(value)) return String(value);
  return null;
}

export interface UseNamedScenariosOptions {
  section: ScenarioSection;
  /**
   * Apply a parsed scenario payload to the page's scenario state.
   * Return false (or throw) to reject the payload; the hook then skips the
   * lever application and shows an error toast.
   */
  applyScenario: (scenario: Record<string, unknown>) => boolean | void;
}

export interface NamedScenariosController {
  items: NamedScenario[];
  loading: boolean;
  error: string | null;
  busy: boolean;
  activeId: number | null;
  appliedToken: number;
  appliedLevers: Record<string, string> | null;
  saveScenario: (
    name: string,
    scenario: Record<string, unknown>,
    levers: Record<string, string> | null,
  ) => Promise<boolean>;
  applySaved: (scenario: NamedScenario) => void;
  deleteSaved: (scenario: NamedScenario) => Promise<void>;
  reload: () => void;
}

/** Card-facing scenario controls (see ``ForecastPlaygroundCard``). */
export interface ScenarioControls {
  items: NamedScenario[];
  loading: boolean;
  error: string | null;
  busy: boolean;
  activeId: number | null;
  appliedToken: number;
  appliedLevers: Record<string, string> | null;
  onSave: (
    name: string,
    levers: Record<string, string> | null,
  ) => Promise<boolean>;
  onApply: (scenario: NamedScenario) => void;
  onDelete: (scenario: NamedScenario) => Promise<void>;
  onReload: () => void;
  /**
   * Saved-scenario overlay wiring (Phase C #10). When present, the scenario
   * bar renders a per-scenario overlay toggle and the card plots the
   * replayed curve with a delta-at-horizon readout.
   */
  overlays?: ScenarioOverlayControls;
}

/** Overlay wiring the playground card uses to replay saved scenarios. */
export interface ScenarioOverlayControls {
  /** Ids currently toggled on as chart overlays. */
  overlayKeys: number[];
  /** Toggle one scenario on/off as an overlay. */
  onToggleOverlay: (scenario: NamedScenario) => void;
  /** Delta-at-horizon readouts keyed by ``scenario-<id>``. */
  readouts: Record<string, string>;
  /** The replayed overlay curves (from ``/api/scenario-overlays``). */
  overlays: ScenarioOverlaySeries[];
}

/**
 * Adapt the hook and a page's current scenario snapshot into the props the
 * playground card expects. ``getScenario`` is called at save time so the
 * latest lever state is captured.
 */
export function toScenarioControls(
  controller: NamedScenariosController,
  getScenario: () => Record<string, unknown>,
  overlays?: ScenarioOverlayControls,
): ScenarioControls {
  return {
    items: controller.items,
    loading: controller.loading,
    error: controller.error,
    busy: controller.busy,
    activeId: controller.activeId,
    appliedToken: controller.appliedToken,
    appliedLevers: controller.appliedLevers,
    onSave: (name, levers) =>
      controller.saveScenario(name, getScenario(), levers),
    onApply: controller.applySaved,
    onDelete: controller.deleteSaved,
    onReload: controller.reload,
    overlays,
  };
}

/**
 * Saved-scenario overlay state for one section (Phase C #10).
 *
 * Toggling a scenario replays its stored payload through
 * ``POST /api/scenario-overlays`` and returns the overlay curves plus the
 * delta-at-horizon readouts the playground card renders. Deterministic:
 * the same toggled ids and horizon always produce the same curves.
 */
export function useScenarioOverlays({
  section,
  months,
}: {
  section: ScenarioSection;
  /** Horizon for the replay; the backend defaults to the saved plan. */
  months: number;
}): ScenarioOverlayControls {
  const [overlayKeys, setOverlayKeys] = useState<number[]>([]);
  const [curves, setCurves] = useState<ScenarioOverlaySeries[]>([]);

  const toggle = useCallback(
    (scenario: NamedScenario) => {
      setOverlayKeys((prev) => {
        const next = prev.includes(scenario.id)
          ? prev.filter((id) => id !== scenario.id)
          : [...prev, scenario.id];
        return next;
      });
    },
    [],
  );

  useEffect(() => {
    if (overlayKeys.length === 0) {
      setCurves([]);
      return;
    }
    let cancelled = false;
    api
      .post<ScenarioOverlays>("/api/scenario-overlays", {
        section,
        ids: overlayKeys,
        months,
      })
      .then((result) => {
        if (!cancelled) setCurves(result.overlays);
      })
      .catch(() => {
        if (!cancelled) setCurves([]);
      });
    return () => {
      cancelled = true;
    };
  }, [section, months, overlayKeys]);

  const readouts = useMemo(() => {
    const result: Record<string, string> = {};
    for (const curve of curves) {
      result[curve.key] = formatSignedMoney(curve.delta_at_horizon);
    }
    return result;
  }, [curves]);

  return { overlayKeys, onToggleOverlay: toggle, readouts, overlays: curves };
}

/** Overlay curves from the hook, mapped onto the card's overlay API. */
export function overlayCurves(
  curves: ScenarioOverlaySeries[],
): OverlayCurve[] {
  return curves.map((curve) => ({
    key: curve.key,
    label: curve.name,
    note: formatSignedMoney(curve.delta_at_horizon),
    points: curve.points,
  }));
}

/**
 * Named-scenario state for one section: list, save, apply, delete and URL
 * restore via ``?scenario=<id>``. Applying a saved scenario restores the
 * page's scenario state through ``applyScenario`` and pushes its lever
 * overrides back into the playground via ``appliedLevers``/``appliedToken``.
 */
export function useNamedScenarios({
  section,
  applyScenario,
}: UseNamedScenariosOptions): NamedScenariosController {
  const [items, setItems] = useState<NamedScenario[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [activeId, setActiveId] = useState<number | null>(null);
  const [appliedToken, setAppliedToken] = useState(0);
  const [appliedLevers, setAppliedLevers] = useState<Record<
    string,
    string
  > | null>(null);
  const [searchParams, setSearchParams] = useSearchParams();
  const applyRef = useRef(applyScenario);
  applyRef.current = applyScenario;
  const urlRestoredRef = useRef(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const result = await api.get<NamedScenario[]>(
        `/api/scenarios?section=${section}`,
      );
      setItems(result);
      setError(null);
    } catch (err: unknown) {
      setError(safeErrorMessage(err));
    } finally {
      setLoading(false);
    }
  }, [section]);

  useEffect(() => {
    void load();
  }, [load]);

  const applySaved = useCallback(
    (scenario: NamedScenario) => {
      const parsed = parseScenarioPayload(scenario.payload, section);
      if (!parsed) {
        toast.error(
          `Scenario "${scenario.name}" is not compatible with this section.`,
        );
        return;
      }
      let accepted: boolean | void;
      try {
        accepted = applyRef.current(parsed.scenario);
      } catch (err: unknown) {
        toast.error(safeErrorMessage(err));
        return;
      }
      if (accepted === false) return;
      setActiveId(scenario.id);
      setAppliedLevers(parsed.levers);
      setAppliedToken((value) => value + 1);
      setSearchParams(
        (prev) => {
          const next = new URLSearchParams(prev);
          next.set("scenario", String(scenario.id));
          return next;
        },
        { replace: true },
      );
    },
    [section, setSearchParams],
  );

  // Restore ``?scenario=<id>`` once the list for this section has loaded.
  useEffect(() => {
    if (loading || error || urlRestoredRef.current) return;
    urlRestoredRef.current = true;
    const wanted = scenarioIdFromParam(searchParams.get("scenario"));
    if (wanted === null) return;
    const match = items.find((item) => item.id === wanted);
    if (match) {
      applySaved(match);
    } else {
      toast.error("The linked scenario was not found.");
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loading, error, items]);

  const saveScenario = useCallback(
    async (
      name: string,
      scenario: Record<string, unknown>,
      levers: Record<string, string> | null,
    ): Promise<boolean> => {
      const trimmed = name.trim();
      if (!trimmed) {
        toast.error("Enter a scenario name first.");
        return false;
      }
      setBusy(true);
      try {
        const payload = buildScenarioPayload(section, scenario, levers);
        await api.post<NamedScenario>("/api/scenarios", {
          section,
          name: trimmed,
          payload,
        });
        toast.success(`Saved scenario "${trimmed}"`);
        await load();
        return true;
      } catch (err: unknown) {
        toast.error(safeErrorMessage(err));
        return false;
      } finally {
        setBusy(false);
      }
    },
    [section, load],
  );

  const deleteSaved = useCallback(
    async (scenario: NamedScenario): Promise<void> => {
      setBusy(true);
      try {
        await api.delete<{ deleted: boolean }>(`/api/scenarios/${scenario.id}`);
        toast.success(`Deleted scenario "${scenario.name}"`);
        setActiveId((current) => (current === scenario.id ? null : current));
        if (activeId === scenario.id) {
          setSearchParams(
            (prev) => {
              const next = new URLSearchParams(prev);
              next.delete("scenario");
              return next;
            },
            { replace: true },
          );
        }
        await load();
      } catch (err: unknown) {
        toast.error(safeErrorMessage(err));
      } finally {
        setBusy(false);
      }
    },
    [activeId, load, setSearchParams],
  );

  return {
    items,
    loading,
    error,
    busy,
    activeId,
    appliedToken,
    appliedLevers,
    saveScenario,
    applySaved,
    deleteSaved,
    reload: () => void load(),
  };
}
