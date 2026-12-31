import { useState } from "react";

import { MortgageSummaryCard } from "@/components/mortgage/MortgageSummaryCard";
import { api } from "@/lib/api";
import { useAsyncData } from "@/lib/hooks";
import type { ReconciliationResponse } from "@/types";

import { LoansReconciliationCard } from "./LoansReconciliationCard";

/**
 * The Loans settings tab (§12.7zo): the mortgage statement summary card
 * (moved from the Payments settings mount) plus the loan reconciliation over
 * assigned-account outflows (moved from the Banking report tab). The
 * summary card's nonce remount keeps the reconciliation fresh after a
 * schedule seed — the same contract the Payments settings tab had.
 */
export function LoansSettingsTab() {
  const reconciliation = useAsyncData<ReconciliationResponse>(
    () => api.get<ReconciliationResponse>("/api/accounts/reconciliation"),
    [],
  );
  // Bumping this remounts the statement cards, refreshing them after the
  // monthly schedule is seeded from the summary card.
  const [documentsNonce, setDocumentsNonce] = useState(0);

  return (
    <div className="space-y-6">
      <MortgageSummaryCard
        key={documentsNonce}
        onScheduleSeeded={() => setDocumentsNonce((value) => value + 1)}
      />

      <LoansReconciliationCard
        reconciliation={reconciliation}
      />
    </div>
  );
}