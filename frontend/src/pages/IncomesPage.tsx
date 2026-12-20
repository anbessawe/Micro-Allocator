import { useParams } from "react-router-dom";

import { SectionTabs } from "@/components/section/SectionTabs";

import { IncomesForecastTab } from "./incomes/IncomesForecastTab";
import { IncomesReportTab } from "./incomes/IncomesReportTab";
import { IncomesSettingsTab } from "./incomes/IncomesSettingsTab";

const TABS = ["report", "forecast", "settings"];

const TAB_DESCRIPTIONS: Record<string, string> = {
  report:
    "Read-only summary of recorded income: totals, category breakdown, monthly series, and the transaction ledger with exports.",
  forecast:
    "Deterministic income projection from saved assumptions; what-if edits here stay temporary until saved.",
  settings:
    "Record one-time income transactions, manage recurring income schedules, and set the assumptions that drive forecasts. Statement and document uploads live in the Imports section.",
};

export function IncomesPage() {
  const { tab = "report" } = useParams<{ tab: string }>();
  const active = TABS.includes(tab) ? tab : "report";
  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-4 md:flex-row md:items-end md:justify-between">
        <div>
          <p className="text-sm font-medium text-muted-foreground">Section</p>
          <h1 className="text-3xl font-semibold tracking-tight">Incomes</h1>
          <p className="mt-1 max-w-2xl text-sm text-muted-foreground">
            {TAB_DESCRIPTIONS[active]}
          </p>
        </div>
        <SectionTabs section="incomes" tab={active} />
      </div>
      {active === "report" && <IncomesReportTab />}
      {active === "forecast" && <IncomesForecastTab />}
      {active === "settings" && <IncomesSettingsTab />}
    </div>
  );
}