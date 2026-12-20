import { useParams } from "react-router-dom";

import { SectionTabs } from "@/components/section/SectionTabs";

import { TaxTab } from "./tax/TaxTab";

const TABS = ["report"];

const TAB_DESCRIPTIONS: Record<string, string> = {
  report:
    "Read-only tax center: realized gains, dividends, quarterly estimated tax, escrow status, wash-sale locks, W-2 withholding records and a CSV export.",
};

export function TaxPage() {
  const { tab = "report" } = useParams<{ tab: string }>();
  const active = TABS.includes(tab) ? tab : "report";
  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-4 md:flex-row md:items-end md:justify-between">
        <div>
          <p className="text-sm font-medium text-muted-foreground">Section</p>
          <h1 className="text-3xl font-semibold tracking-tight">Tax</h1>
          <p className="mt-1 max-w-2xl text-sm text-muted-foreground">
            {TAB_DESCRIPTIONS[active]}
          </p>
        </div>
        <SectionTabs
          section="tax"
          tab={active}
          tabs={[{ value: "report", label: "Report" }]}
        />
      </div>
      {active === "report" && <TaxTab />}
    </div>
  );
}