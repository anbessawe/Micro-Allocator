import { api } from "@/lib/api";
import { useAsyncData } from "@/lib/hooks";
import { ErrorState, LoadingState } from "@/components/common/States";
import { MerchantRulesCard } from "@/components/imports/MerchantRulesCard";
import type { Category } from "@/types";

/**
 * §12.2 Imports hub — rules tab: merchant-rule management fed by the shared
 * category list (``GET /api/tracker/categories``), with the same
 * loading/error handling the rest of the hub uses.
 */
export function ImportsRulesTab() {
  const categories = useAsyncData(
    () => api.get<Category[]>("/api/tracker/categories"),
    [],
  );

  if (categories.loading && !categories.data) {
    return <LoadingState label="Loading categories…" />;
  }
  if (categories.error && !categories.data) {
    return <ErrorState message={categories.error} onRetry={categories.reload} />;
  }

  return <MerchantRulesCard categories={categories.data ?? []} />;
}