/**
 * §12.7zxn: the read-only Transaction Activity ledger of a mortgage
 * statement.
 *
 * Shared by the import preview (the statement's ``fields.activity_rows``,
 * via ``mortgageActivityRows``) and the mortgage data views
 * (``MortgageSummaryCard``'s committed statement's ``activity`` children)
 * — one table so the two can never drift. A statement with no activity
 * lines renders NOTHING (an older commit, or a statement that prints no
 * Transaction Activity section).
 */
import { formatDate, formatMoney } from "@/lib/format";
import type { MortgageActivityRow } from "@/lib/documents";

export function MortgageActivityTable({
  rows,
}: {
  rows: MortgageActivityRow[];
}): React.ReactElement | null {
  if (rows.length === 0) return null;
  return (
    <div className="space-y-1.5 rounded-lg border bg-muted/30 p-3">
      <p className="text-sm font-medium">Transaction activity</p>
      <table className="w-full text-sm">
        <thead>
          <tr className="border-b text-left text-xs text-muted-foreground">
            <th className="py-1 pr-3 font-medium">Date</th>
            <th className="py-1 pr-3 font-medium">Description</th>
            <th className="py-1 pr-3 text-right font-medium">Charges</th>
            <th className="py-1 text-right font-medium">Payments</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row, index) => (
            <tr
              key={`${row.date ?? "row"}-${index}`}
              className="border-b last:border-b-0"
            >
              <td className="py-1 pr-3">{formatDate(row.date)}</td>
              <td className="py-1 pr-3">{row.description}</td>
              <td className="py-1 pr-3 text-right">
                {formatMoney(row.charges)}
              </td>
              <td className="py-1 text-right">
                {formatMoney(row.payments)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}