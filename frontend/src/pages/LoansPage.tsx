import { useParams } from "react-router-dom";

import { SectionTabs } from "@/components/section/SectionTabs";

import { LoansForecastTab } from "./loans/LoansForecastTab";
import { LoansReportTab } from "./loans/LoansReportTab";
import { LoansSettingsTab } from "./loans/LoansSettingsTab";

const TABS = ["report", "forecast", "settings"];

const TAB_DESCRIPTIONS: Record<string, string> = {
  report:
    "Read-only combined debt overview: the total remaining balance, monthly payment and paydown across every loan, one row per lender/loan number.",
  forecast:
    "Deterministic per-loan payoff planning: month-by-month amortization of a committed statement with an optional extra-principal what-if. Nothing is saved.",
  settings:
    "The mortgage statement summary (payment split, balance, schedule seeding) and the loan reconciliation over assigned-account outflows. Statement uploads live in the Imports section.",
};

export function LoansPage() {
  const { tab = "report" } = useParams<{ tab: string }>();
  const active = TABS.includes(tab) ? tab : "report";
  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-4 md:flex-row md:items-end md:justify-between">
        <div>
          <p className="text-sm font-medium text-muted-foreground">Section</p>
          <h1 className="text-3xl font-semibold tracking-tight">Loans</h1>
          <p className="mt-1 max-w-2xl text-sm text-muted-foreground">
            {TAB_DESCRIPTIONS[active]}
          </p>
        </div>
        <SectionTabs section="loans" tab={active} />
      </div>
      {active === "report" && <LoansReportTab />}
      {active === "forecast" && <LoansForecastTab />}
      {active === "settings" && <LoansSettingsTab />}
    </div>
  );
}