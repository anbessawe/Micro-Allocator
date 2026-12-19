import type { BaselineMethod } from "@/types";

/**
 * Build the category-baselines URL with method/outlier query params.
 *
 * `method` is only appended when it differs from the `"mean"` default and
 * `exclude_outliers` only when true, so the default call produces a URL
 * identical to `baseUrl` (back-compat for caches and snapshots). Existing
 * query parameters on `baseUrl` are preserved and new ones appended.
 * Pure and deterministic: no fetches, no global state.
 */
export function categoryBaselinesUrl(
  baseUrl: string,
  method: BaselineMethod,
  excludeOutliers: boolean,
): string {
  const queryIndex = baseUrl.indexOf("?");
  const path = queryIndex === -1 ? baseUrl : baseUrl.slice(0, queryIndex);
  const query = queryIndex === -1 ? "" : baseUrl.slice(queryIndex + 1);

  const params = new URLSearchParams(query);
  if (method !== "mean") {
    params.set("method", method);
  }
  if (excludeOutliers === true) {
    params.set("exclude_outliers", "true");
  }

  const serialized = params.toString();
  if (!serialized) return baseUrl;
  return `${path}?${serialized}`;
}