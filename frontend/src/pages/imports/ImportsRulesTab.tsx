import { api } from "@/lib/api";
import { useAsyncData } from "@/lib/hooks";
import { ErrorState, LoadingState } from "@/components/common/States";
import { CategoriesCard } from "@/components/imports/CategoriesCard";
import { MerchantRulesCard } from "@/components/imports/MerchantRulesCard";
import type { Category } from "@/types";

/**
 * §12.2 Imports hub — rules tab: the category list (with per-category usage
 * and delete-with-replacement) above merchant-rule management, both fed by
 * the shared category list (``GET /api/tracker/categories``), with the same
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

  return (
    <div className="space-y-6">
      <CategoriesCard
        categories={categories.data ?? []}
        onDeleted={categories.reload}
      />
      <MerchantRulesCard categories={categories.data ?? []} />
    </div>
  );
}