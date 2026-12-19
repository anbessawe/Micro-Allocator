import { useParams } from "react-router-dom";

import { SectionTabs } from "@/components/section/SectionTabs";

import { OverallForecastTab } from "./overall/OverallForecastTab";
import { OverallReportTab } from "./overall/OverallReportTab";
import { OverallSettingsTab } from "./overall/OverallSettingsTab";

const TABS = ["report", "forecast", "settings"];

const TAB_DESCRIPTIONS: Record<string, string> = {
  report:
    "Read-only consolidated standing: income, payments, investment flows, cash flow, and how they combine into net worth.",
  forecast:
    "Combined projection across income, payments, and investments from saved assumptions; what-ifs stay temporary until saved.",
  settings:
    "Set the planning targets and assumptions that drive the combined Overall projections.",
};

export function OverallPage() {
  const { tab = "report" } = useParams<{ tab: string }>();
  const active = TABS.includes(tab) ? tab : "report";
  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-4 md:flex-row md:items-end md:justify-between">
        <div>
          <p className="text-sm font-medium text-muted-foreground">Section</p>
          <h1 className="text-3xl font-semibold tracking-tight">Overall</h1>
          <p className="mt-1 max-w-2xl text-sm text-muted-foreground">
            {TAB_DESCRIPTIONS[active]}
          </p>
        </div>
        <SectionTabs section="overall" tab={active} />
      </div>
      {active === "report" && <OverallReportTab />}
      {active === "forecast" && <OverallForecastTab />}
      {active === "settings" && <OverallSettingsTab />}
    </div>
  );
}