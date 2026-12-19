import { Plus, Trash2 } from "lucide-react";

import { Field } from "@/components/forms/Field";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  CADENCE_LABELS,
  CADENCE_VALUES,
  isCadenceValue,
  isIntegerInRange,
  isIsoDateString,
  validatePositiveAmount,
  type CadenceValue,
} from "@/lib/format";
import type { RecurringEntry, RecurringScenarioEntry } from "@/types";

export interface ScenarioScheduleDraft {
  key: string;
  label: string;
  amount: string;
  start_date: string;
  duration_months: string;
  cadence: string;
}

export function scenarioFromRecurring(
  entries: RecurringEntry[],
): ScenarioScheduleDraft[] {
  return entries.map((entry) => ({
    key: `entry-${entry.id}`,
    label: `${entry.description} (${entry.category})`,
    amount: entry.amount,
    start_date: entry.start_date,
    duration_months: String(entry.duration_months),
    cadence: entry.cadence,
  }));
}

export function validateScenarioSchedules(
  rows: ScenarioScheduleDraft[],
): string | null {
  for (let index = 0; index < rows.length; index += 1) {
    const row = rows[index];
    const prefix = rows.length > 1 ? `Schedule ${index + 1}: ` : "";
    if (validatePositiveAmount(row.amount) === null) {
      return `${prefix}amount must be positive with up to 2 decimals.`;
    }
    if (!isIsoDateString(row.start_date)) {
      return `${prefix}start date must be a valid YYYY-MM-DD date.`;
    }
    if (!isIntegerInRange(row.duration_months, 0, 600)) {
      return `${prefix}duration must be 0 (ongoing) or a whole number up to 600 months.`;
    }
    if (!isCadenceValue(row.cadence)) {
      return `${prefix}cadence must be monthly, quarterly, annual or one-time.`;
    }
  }
  return null;
}

export function scenarioRequestEntries(
  rows: ScenarioScheduleDraft[],
): RecurringScenarioEntry[] {
  return rows.map((row) => {
    const cadence: CadenceValue = isCadenceValue(row.cadence)
      ? row.cadence
      : "monthly";
    const entry: RecurringScenarioEntry = {
      amount: row.amount.trim(),
      start_date: row.start_date.trim(),
      duration_months: Number.parseInt(row.duration_months, 10),
    };
    if (cadence !== "monthly") {
      entry.cadence = cadence;
    }
    return entry;
  });
}

export function ScenarioScheduleEditor({
  rows,
  onChange,
  disabled = false,
  idPrefix,
}: {
  rows: ScenarioScheduleDraft[];
  onChange: (rows: ScenarioScheduleDraft[]) => void;
  disabled?: boolean;
  idPrefix: string;
}) {
  function updateRow(key: string, patch: Partial<ScenarioScheduleDraft>) {
    onChange(
      rows.map((row) => (row.key === key ? { ...row, ...patch } : row)),
    );
  }

  function addRow() {
    onChange([
      ...rows,
      {
        key: `custom-${Date.now()}-${rows.length}`,
        label: `What-if schedule ${rows.length + 1}`,
        amount: "",
        start_date: new Date().toISOString().slice(0, 10),
        duration_months: "0",
        cadence: "monthly",
      },
    ]);
  }

  return (
    <div className="space-y-3">
      {rows.length === 0 && (
        <p className="text-sm text-muted-foreground">
          No saved recurring schedules. The forecast will use the historical
          monthly average or the recurring override below. You can add a
          temporary what-if schedule here.
        </p>
      )}
      {rows.map((row, index) => {
        const suffix = `${idPrefix}-${row.key}`;
        return (
          <div
            key={row.key}
            className="grid gap-3 rounded-lg border bg-muted/30 p-3 md:grid-cols-[minmax(0,1.4fr)_1fr_1fr_1fr_auto]"
          >
            <Field label="Schedule" htmlFor={`${suffix}-label`}>
              <Input
                id={`${suffix}-label`}
                value={row.label}
                readOnly
                disabled={disabled}
                className="bg-muted/50"
              />
            </Field>
            <Field
              label="Monthly amount (USD)"
              htmlFor={`${suffix}-amount`}
            >
              <Input
                id={`${suffix}-amount`}
                inputMode="decimal"
                value={row.amount}
                onChange={(event) =>
                  updateRow(row.key, { amount: event.target.value })
                }
                disabled={disabled}
              />
            </Field>
            <Field label="Start date" htmlFor={`${suffix}-start`}>
              <Input
                id={`${suffix}-start`}
                type="date"
                value={row.start_date}
                onChange={(event) =>
                  updateRow(row.key, { start_date: event.target.value })
                }
                disabled={disabled}
              />
            </Field>
            <Field
              label="Duration (months)"
              htmlFor={`${suffix}-duration`}
              hint="0 = ongoing"
            >
              <div className="flex items-start gap-1">
                <Input
                  id={`${suffix}-duration`}
                  inputMode="numeric"
                  value={row.duration_months}
                  onChange={(event) =>
                    updateRow(row.key, {
                      duration_months: event.target.value,
                    })
                  }
                  disabled={disabled}
                />
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  className="shrink-0 text-destructive hover:text-destructive"
                  onClick={() =>
                    onChange(rows.filter((item) => item.key !== row.key))
                  }
                  disabled={disabled}
                  aria-label={`Remove schedule ${index + 1}`}
                >
                  <Trash2 className="size-4" />
                </Button>
              </div>
            </Field>
            <Field label="Cadence" htmlFor={`${suffix}-cadence`}>
              <Select
                value={isCadenceValue(row.cadence) ? row.cadence : "monthly"}
                onValueChange={(value) =>
                  updateRow(row.key, { cadence: value })
                }
                disabled={disabled}
              >
                <SelectTrigger id={`${suffix}-cadence`}>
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
          </div>
        );
      })}
      <Button
        type="button"
        variant="outline"
        size="sm"
        onClick={addRow}
        disabled={disabled}
      >
        <Plus className="size-3.5" />
        Add what-if schedule
      </Button>
    </div>
  );
}
