import { useParams } from "react-router-dom";

import { SectionTabs } from "@/components/section/SectionTabs";

import { ImportsHistoryTab } from "./imports/ImportsHistoryTab";
import { ImportsInboxTab } from "./imports/ImportsInboxTab";
import { ImportsRulesTab } from "./imports/ImportsRulesTab";
import { useImportsRevision } from "./imports/importsRevision";

const TABS = ["inbox", "history", "rules"];

const TAB_DESCRIPTIONS: Record<string, string> = {
  inbox:
    "Select a folder (or drop files) to queue every importable statement, review each preview, and commit explicitly — nothing lands in the ledger until you commit.",
  history:
    "Every committed import batch and document audit row, newest first, with per-row undo for batches.",
  rules:
    "Merchant description patterns that assign a category when a bank's CSV export carries none.",
};

const TABS_UI = [
  { value: "inbox", label: "Inbox" },
  { value: "history", label: "History" },
  { value: "rules", label: "Rules" },
];

export function ImportsPage() {
  const { tab = "inbox" } = useParams<{ tab: string }>();
  const active = TABS.includes(tab) ? tab : "inbox";
  // §12.7zk: the shared revision — switching tabs remounts the History tab
  // which refetches when the revision changed (a commit happened on the
  // Inbox tab while it was unmounted).
  const revision = useImportsRevision();
  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-4 md:flex-row md:items-end md:justify-between">
        <div>
          <p className="text-sm font-medium text-muted-foreground">Section</p>
          <h1 className="text-3xl font-semibold tracking-tight">Imports</h1>
          <p className="mt-1 max-w-2xl text-sm text-muted-foreground">
            {TAB_DESCRIPTIONS[active]}
          </p>
        </div>
        <SectionTabs section="imports" tab={active} tabs={TABS_UI} />
      </div>
      {active === "inbox" && <ImportsInboxTab />}
      {active === "history" && <ImportsHistoryTab key={revision} />}
      {active === "rules" && <ImportsRulesTab />}
    </div>
  );
}