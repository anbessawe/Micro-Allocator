import { Link } from "react-router-dom";
import { ListPlus } from "lucide-react";

import { api } from "@/lib/api";
import { useAsyncData } from "@/lib/hooks";
import { ErrorState, LoadingState } from "@/components/common/States";
import { BankCategoryAliasesCard } from "@/components/imports/BankCategoryAliasesCard";
import { CategoriesCard } from "@/components/imports/CategoriesCard";
import { MerchantRulesCard } from "@/components/imports/MerchantRulesCard";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import type { Category, MerchantRule } from "@/types";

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
 * §12.7v follow-up + §12.7zh: the compact rule-set summary the Banking
 * settings tab shows instead of the full card. Rule authoring lives in ONE
 * place (Imports → Rules); this card only reports the rule set's size and
 * links there, so the 95-rule list never renders twice.
 */
export function MerchantRulesSummaryCard() {
  const rules = useAsyncData(() => api.get<MerchantRule[]>("/api/imports/rules"), []);

  if (rules.loading && !rules.data) {
    return (
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <ListPlus className="size-4" />
            Merchant rules
          </CardTitle>
        </CardHeader>
        <CardContent>
          <LoadingState label="Loading merchant rules…" />
        </CardContent>
      </Card>
    );
  }
  if (rules.error !== null && rules.data === null) {
    return (
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <ListPlus className="size-4" />
            Merchant rules
          </CardTitle>
        </CardHeader>
        <CardContent>
          <ErrorState message={rules.error} onRetry={rules.reload} />
        </CardContent>
      </Card>
    );
  }

  const count = (rules.data ?? []).length;

  return (
    <Card>
      <CardHeader className="flex-row flex-wrap items-start justify-between gap-3">
        <div className="space-y-1">
          <CardTitle className="flex items-center gap-2">
            <ListPlus className="size-4" />
            Merchant rules
          </CardTitle>
          <CardDescription>
            {count === 0
              ? "No rules yet — merchant patterns that assign a category land here."
              : `${count} rule(s) map merchant patterns to categories. Managed in Imports → Rules.`}
          </CardDescription>
        </div>
        <Button variant="outline" size="sm" asChild>
          <Link to="/imports/rules">Manage rules</Link>
        </Button>
      </CardHeader>
    </Card>
  );
}