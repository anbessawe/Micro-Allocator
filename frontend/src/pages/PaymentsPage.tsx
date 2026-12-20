import { useParams } from "react-router-dom";

import { SectionTabs } from "@/components/section/SectionTabs";

import { PaymentsForecastTab } from "./payments/PaymentsForecastTab";
import { PaymentsReportTab } from "./payments/PaymentsReportTab";
import { PaymentsSettingsTab } from "./payments/PaymentsSettingsTab";

const TABS = ["report", "forecast", "settings"];

const TAB_DESCRIPTIONS: Record<string, string> = {
  report:
    "Read-only outflow summary: totals, category breakdown, monthly series, and the payment transaction ledger with exports.",
  forecast:
    "Deterministic payment projection from saved assumptions; what-if edits here stay temporary until saved.",
  settings:
    "Record one-time payment outflows, manage recurring payment schedules, and set the assumptions that drive forecasts. Statement and document uploads live in the Imports section.",
};

export function PaymentsPage() {
  const { tab = "report" } = useParams<{ tab: string }>();
  const active = TABS.includes(tab) ? tab : "report";
  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-4 md:flex-row md:items-end md:justify-between">
        <div>
          <p className="text-sm font-medium text-muted-foreground">Section</p>
          <h1 className="text-3xl font-semibold tracking-tight">Payments</h1>
          <p className="mt-1 max-w-2xl text-sm text-muted-foreground">
            {TAB_DESCRIPTIONS[active]}
          </p>
        </div>
        <SectionTabs section="payments" tab={active} />
      </div>
      {active === "report" && <PaymentsReportTab />}
      {active === "forecast" && <PaymentsForecastTab />}
      {active === "settings" && <PaymentsSettingsTab />}
    </div>
  );
}