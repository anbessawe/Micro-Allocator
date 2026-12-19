import { useParams } from "react-router-dom";

import { SectionTabs } from "@/components/section/SectionTabs";

import { InvestmentsForecastTab } from "./investments/InvestmentsForecastTab";
import { InvestmentsReportTab } from "./investments/InvestmentsReportTab";
import { InvestmentsSettingsTab } from "./investments/InvestmentsSettingsTab";
import { InvestmentsTaxTab } from "./investments/InvestmentsTaxTab";

const TABS = ["report", "forecast", "settings", "tax"];

const TAB_DESCRIPTIONS: Record<string, string> = {
  report:
    "Read-only portfolio view: buckets, scorecard, positions, engine cash, wash-sale locks, and the recent ledger.",
  forecast:
    "Deterministic portfolio projection from strategy assumptions; what-if edits here stay temporary until saved.",
  settings:
    "Record deposits and payouts, pause or resume new buys, and tune the strategy settings that drive the engine.",
  tax:
    "Realized gains, dividends, quarterly estimated tax, escrow swept vs. unswept, and active 31-day wash-sale lockouts with a CSV export.",
};

export function InvestmentsPage() {
  const { tab = "report" } = useParams<{ tab: string }>();
  const active = TABS.includes(tab) ? tab : "report";
  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-4 md:flex-row md:items-end md:justify-between">
        <div>
          <p className="text-sm font-medium text-muted-foreground">Section</p>
          <h1 className="text-3xl font-semibold tracking-tight">Investments</h1>
          <p className="mt-1 max-w-2xl text-sm text-muted-foreground">
            {TAB_DESCRIPTIONS[active]}
          </p>
        </div>
        <SectionTabs
          section="investments"
          tab={active}
          tabs={[
            { value: "report", label: "Report" },
            { value: "forecast", label: "Forecast" },
            { value: "settings", label: "Settings" },
            { value: "tax", label: "Tax" },
          ]}
        />
      </div>
      {active === "report" && <InvestmentsReportTab />}
      {active === "forecast" && <InvestmentsForecastTab />}
      {active === "settings" && <InvestmentsSettingsTab />}
      {active === "tax" && <InvestmentsTaxTab />}
    </div>
  );
}
