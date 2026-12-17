import type { ColDef } from "ag-grid-community";

import { DataGrid } from "@/components/grid/DataGrid";
import { moneyFormatter, percentFormatter } from "@/components/grid/renderers";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";

export interface CategoryRow {
  category: string;
  amount: string;
  percentage: string;
}

const columns: ColDef<CategoryRow>[] = [
  { field: "category", headerName: "Category", minWidth: 160 },
  { field: "amount", headerName: "Amount", valueFormatter: moneyFormatter },
  {
    field: "percentage",
    headerName: "Share",
    maxWidth: 140,
    valueFormatter: percentFormatter,
  },
];

export function categoryRows(
  amounts: Record<string, string>,
  percentages: Record<string, string>,
): CategoryRow[] {
  return Object.entries(amounts).map(([category, amount]) => ({
    category,
    amount,
    percentage: percentages[category] ?? "0.00",
  }));
}

export function CategoryBreakdownCard({
  title,
  description,
  amounts,
  percentages,
  emptyMessage,
}: {
  title: string;
  description: string;
  amounts: Record<string, string>;
  percentages: Record<string, string>;
  emptyMessage: string;
}) {
  const rows = categoryRows(amounts, percentages);
  return (
    <Card>
      <CardHeader>
        <CardTitle>{title}</CardTitle>
        <CardDescription>{description}</CardDescription>
      </CardHeader>
      <CardContent>
        <DataGrid<CategoryRow>
          rowData={rows}
          columnDefs={columns}
          height={Math.min(360, Math.max(180, 92 + rows.length * 40))}
          emptyMessage={emptyMessage}
          getRowId={({ data }) => data.category}
        />
      </CardContent>
    </Card>
  );
}
