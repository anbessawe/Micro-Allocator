import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { cn } from "@/lib/utils";

export interface SliderFieldProps {
  /** Lever label, e.g. "Salary (USD/month)". */
  label: string;
  id: string;
  /** Current lever value as a decimal string (exact source of truth). */
  value: string;
  onChange: (value: string) => void;
  /** Inclusive slider range. */
  min: number;
  max: number;
  /** Slider step (drag granularity). */
  step?: number;
  /** Helper text under the control. */
  hint?: string;
  /** The saved baseline value; enables the per-lever reset button. */
  baseline?: string;
  /** Called when the user hits the per-lever reset. */
  onReset?: () => void;
  /** Formats the live readout (defaults to plain number). */
  formatValue?: (value: string) => string;
}

/** Normalize a typed value to plain decimal string without trailing dots. */
function sanitize(raw: string): string {
  const trimmed = raw.trim();
  if (trimmed === "" || trimmed === "-" || trimmed === ".") return trimmed;
  if (/^-?\d*$/.test(trimmed)) return trimmed;
  if (/^-?\d*\.\d*$/.test(trimmed)) return trimmed;
  return raw.trim();
}

/**
 * The universal forecast lever: a range slider for exploration with a live
 * numeric readout, plus a pencil toggle that swaps in an exact number input
 * for precision. Never shows both at once.
 */
export function SliderField({
  label,
  id,
  value,
  onChange,
  min,
  max,
  step = 1,
  hint,
  baseline,
  onReset,
  formatValue,
}: SliderFieldProps) {
  const [exactMode, setExactMode] = useState(false);
  const numeric = Number(value);
  const validNumber = value.trim() !== "" && Number.isFinite(numeric);
  const clamped = validNumber ? Math.min(Math.max(numeric, min), max) : min;
  const readout = formatValue ? formatValue(value) : value;
  const dirty =
    baseline !== undefined &&
    onReset !== undefined &&
    value.trim() !== baseline.trim();

  // Keep the slider usable while typing partial values ("-", "1.") by only
  // clamping the slider thumb, never the text value.
  function handleSlider(next: number) {
    onChange(String(next));
  }

  return (
    <div className="space-y-1.5">
      <div className="flex items-center justify-between gap-2">
        <Label htmlFor={id} className="text-sm">
          {label}
        </Label>
        <div className="flex items-center gap-1">
          {dirty ? (
            <Button
              type="button"
              variant="ghost"
              size="sm"
              className="h-6 px-2 text-xs text-muted-foreground"
              onClick={onReset}
              aria-label={`Reset ${label}`}
            >
              ↺ reset
            </Button>
          ) : null}
          <span
            className={cn(
              "tabular-nums text-sm font-medium",
              !validNumber && "text-destructive",
            )}
          >
            {readout}
          </span>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            className="h-6 w-7 px-0 text-muted-foreground"
            onClick={() => setExactMode((prev) => !prev)}
            aria-label={exactMode ? `Use slider for ${label}` : `Type exact ${label}`}
            title={exactMode ? "Switch to slider" : "Type an exact value"}
          >
            {exactMode ? "≡" : "✎"}
          </Button>
        </div>
      </div>

      {exactMode ? (
        <Input
          id={id}
          inputMode="decimal"
          value={value}
          onChange={(event) => onChange(sanitize(event.target.value))}
          className="h-8"
          aria-label={`${label} exact value`}
        />
      ) : (
        <input
          id={id}
          type="range"
          min={min}
          max={max}
          step={step}
          value={clamped}
          aria-valuetext={readout}
          onChange={(event) => handleSlider(Number(event.target.value))}
          className="h-2 w-full cursor-pointer appearance-none rounded-full bg-muted accent-indigo-600"
        />
      )}

      {hint ? (
        <p className="text-xs text-muted-foreground">{hint}</p>
      ) : (
        <p className="text-xs text-muted-foreground">
          {min} to {max}
        </p>
      )}
    </div>
  );
}