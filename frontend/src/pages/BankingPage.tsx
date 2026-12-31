import { useParams } from "react-router-dom";

import { SectionTabs } from "@/components/section/SectionTabs";

import { AllTransactionsTab } from "./banking/AllTransactionsTab";
import { BankingForecastTab } from "./banking/BankingForecastTab";
import { BankingReportTab } from "./banking/BankingReportTab";
import { BankingSettingsTab } from "./banking/BankingSettingsTab";

const TABS = ["report", "transactions", "forecast", "settings"];

const TAB_DESCRIPTIONS: Record<string, string> = {
  report:
    "Read-only banking overview: every account grouped by type, monthly money in/out per account, and the transaction-assignment backfill surface. The loan cards live in the Loans section.",
  transactions:
    "Every ledger transaction as one row with where it ends up (the \"Goes to\" column) — switch views (All / Incomes / Payments / Loans / Mortgages / Transfers), re-file rows in place, or select many rows and apply a value to all of them at once.",
  forecast:
    "Per-account balance curves with trailing-average projections (§5.5). The combined debt summary (D13) and the per-loan payoff planner live in the Loans section.",
  settings:
    "Manage accounts (banks, cards, lenders), bind historical transactions to them, and set the account kinds the Banking report groups by.",
};

export function BankingPage() {
  const { tab = "report" } = useParams<{ tab: string }>();
  const active = TABS.includes(tab) ? tab : "report";
  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-4 md:flex-row md:items-end md:justify-between">
        <div>
          <p className="text-sm font-medium text-muted-foreground">Section</p>
          <h1 className="text-3xl font-semibold tracking-tight">Banking</h1>
          <p className="mt-1 max-w-2xl text-sm text-muted-foreground">
            {TAB_DESCRIPTIONS[active]}
          </p>
        </div>
        <SectionTabs
          section="banking"
          tab={active}
          tabs={[
            { value: "report", label: "Report" },
            // §12.7zxk: the all-transactions tab — its own view so the
            // full-ledger grid gets the whole page (tall + big pages).
            { value: "transactions", label: "Transactions" },
            { value: "forecast", label: "Forecast" },
            { value: "settings", label: "Settings" },
          ]}
        />
      </div>
      {active === "report" && <BankingReportTab />}
      {active === "transactions" && <AllTransactionsTab />}
      {active === "forecast" && <BankingForecastTab />}
      {active === "settings" && <BankingSettingsTab />}
    </div>
  );
}