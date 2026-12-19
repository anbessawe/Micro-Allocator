import { api } from "@/lib/api";

export interface DeflateResponse {
  values: string[];
}

/**
 * Deflate a money curve to today's purchasing power.
 *
 * Deterministic: value i is divided by (1 + rate)^i where rate is
 * monthly_rate_percent / 100; the first value is never discounted. The
 * backend does the Decimal math, so the response is a money-string array
 * the UI formats directly. On failure the caller keeps the nominal curve.
 */
export async function deflateMoneyCurve(
  values: string[],
  monthlyRatePercent: string,
): Promise<string[]> {
  const result = await api.post<DeflateResponse>("/api/deflate", {
    values,
    monthly_rate_percent: monthlyRatePercent,
  });
  return result.values;
}