import { useParams } from "react-router-dom";

import { SectionTabs } from "@/components/section/SectionTabs";

import { BankingReportTab } from "./banking/BankingReportTab";
import { BankingSettingsTab } from "./banking/BankingSettingsTab";

const TABS = ["report", "settings"];

const TAB_DESCRIPTIONS: Record<string, string> = {
  report:
    "Read-only banking overview: every account grouped by type, monthly money in/out per account, and the unbound-transaction backfill surface.",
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
        <SectionTabs section="banking" tab={active} />
      </div>
      {active === "report" && <BankingReportTab />}
      {active === "settings" && <BankingSettingsTab />}
    </div>
  );
}