import { api } from "@/lib/api";
import { useAsyncData } from "@/lib/hooks";
import { ErrorState, LoadingState } from "@/components/common/States";
import { BankCategoryAliasesCard } from "@/components/imports/BankCategoryAliasesCard";
import { CategoriesCard } from "@/components/imports/CategoriesCard";
import { MerchantRulesCard } from "@/components/imports/MerchantRulesCard";
import type { Category } from "@/types";

/**
 * §12.2 Imports hub — rules tab: three cards — the category list (with
 * per-category usage and delete-with-replacement), merchant-rule management
 * (both fed by the shared category list, ``GET /api/tracker/categories``),
 * and the persisted bank-category mappings (``GET /api/imports/aliases``) —
 * with the same loading/error handling the rest of the hub uses.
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
      <BankCategoryAliasesCard />
    </div>
  );
}

/**
 * §12.7v follow-up: the merchant-rules management card standalone (its own
 * category fetch) — the Banking settings tab embeds it so rule authoring
 * lives next to the accounts the rules' imports feed.
 */
export function MerchantRulesSettingsCard() {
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