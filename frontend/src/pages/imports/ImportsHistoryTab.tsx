import { ImportsHistoryCard } from "@/components/imports/ImportsHistoryCard";

/**
 * §12.2 Imports hub — history tab. §12.7zh consolidated it: every commit
 * (CSV batches + document audit rows) renders in ONE table, joined by the
 * batch's ``document_import_id``. Loading/empty/error states come from the
 * card itself.
 */
export function ImportsHistoryTab() {
  return <ImportsHistoryCard />;
}