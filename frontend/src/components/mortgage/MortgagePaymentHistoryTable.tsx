/**
 * §12.7zxk: the read-only past-payments breakdown of a mortgage statement.
 *
 * Shared by the import preview (the statement's ``fields.payment_history``,
 * via ``mortgagePaymentRows``) and the mortgage data views
 * (``MortgageSummaryCard``'s committed statement's ``payments`` children,
 * §slice A) — one table so the two can never drift. A statement with no
 * history rows renders NOTHING (an older commit, or a statement that
 * prints no history section).
 */
import { formatDate, formatMoney } from "@/lib/format";
import type { MortgagePaymentRow } from "@/lib/documents";

export function MortgagePaymentHistoryTable({
  rows,
}: {
  rows: MortgagePaymentRow[];
}): React.ReactElement | null {
  if (rows.length === 0) return null;
  return (
    <div className="space-y-1.5 rounded-lg border bg-muted/30 p-3">
      <p className="text-sm font-medium">Payment history</p>
      <table className="w-full text-sm">
        <thead>
          <tr className="border-b text-left text-xs text-muted-foreground">
            <th className="py-1 pr-3 font-medium">Date</th>
            <th className="py-1 pr-3 text-right font-medium">P&amp;I</th>
            <th className="py-1 pr-3 text-right font-medium">Escrow</th>
            <th className="py-1 pr-3 text-right font-medium">Total</th>
            <th className="py-1 text-right font-medium">YTD interest</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row, index) => (
            <tr key={`${row.payment_date ?? "row"}-${index}`} className="border-b last:border-b-0">
              <td className="py-1 pr-3">{formatDate(row.payment_date)}</td>
              <td className="py-1 pr-3 text-right">
                {formatMoney(row.principal_and_interest)}
              </td>
              <td className="py-1 pr-3 text-right">{formatMoney(row.escrow)}</td>
              <td className="py-1 pr-3 text-right">{formatMoney(row.total)}</td>
              <td className="py-1 text-right">{formatMoney(row.ytd_interest)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}