import { ImportHistoryCard } from "@/components/imports/ImportHistoryCard";
import { DocumentImportsHistoryCard } from "@/components/imports/DocumentImportsHistoryCard";

/**
 * §12.2 Imports hub — history tab: the CSV/statement import batches (with
 * per-row undo) stacked above the document audit rows. Loading/empty/error
 * states come from the cards themselves.
 */
export function ImportsHistoryTab() {
  return (
    <div className="space-y-6">
      <ImportHistoryCard />
      <DocumentImportsHistoryCard />
    </div>
  );
}