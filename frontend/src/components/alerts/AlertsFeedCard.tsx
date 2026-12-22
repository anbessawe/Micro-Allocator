import { BellRing, RefreshCw } from "lucide-react";

import { EmptyState, ErrorState, LoadingState } from "@/components/common/States";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { api } from "@/lib/api";
import { formatAlertDueDate, severityBadge } from "@/lib/alerts";
import { useAsyncData } from "@/lib/hooks";
import { cn } from "@/lib/utils";
import type { AlertsResponse } from "@/types";

/**
 * §11.7: the web-only alerts feed — bills due within the horizon, projected
 * balance dips, calibration drift and low-OCR-confidence documents. Read
 * only; the backend sorts by severity (critical first) then key. Loading,
 * empty and error states included; the horizon is fixed at the API default
 * (14 days) for v1.
 */
export function AlertsFeedCard() {
  const feed = useAsyncData(() => api.get<AlertsResponse>("/api/alerts"), []);

  return (
    <Card>
      <CardHeader className="flex-row flex-wrap items-end justify-between gap-3">
        <div>
          <CardTitle className="flex items-center gap-2">
            <BellRing className="size-4" />
            Alerts
          </CardTitle>
          <CardDescription>
            {feed.data
              ? `${feed.data.alerts.length} alert(s) as of ${feed.data.as_of}.`
              : "Bills due soon, balance dips, forecast drift, missing deposits and OCR warnings."}
          </CardDescription>
        </div>
        <Button
          type="button"
          variant="outline"
          onClick={feed.reload}
          disabled={feed.loading}
        >
          <RefreshCw
            className={cn("size-3.5", feed.loading && "animate-spin")}
          />
          Refresh
        </Button>
      </CardHeader>
      <CardContent className="space-y-2">
        {feed.loading && feed.data === null && (
          <LoadingState label="Loading alerts…" />
        )}
        {feed.error !== null && feed.data === null && (
          <ErrorState message={feed.error} onRetry={feed.reload} />
        )}
        {feed.data !== null && feed.data.alerts.length === 0 && (
          <EmptyState
            title="No alerts"
            description="Nothing is due, dipping or drifting right now."
          />
        )}
        {feed.data !== null &&
          feed.data.alerts.map((alert) => {
            const badge = severityBadge(alert.severity);
            return (
              <div
                key={alert.key}
                className="flex flex-wrap items-center gap-2 rounded-md border px-3 py-2 text-sm"
              >
                <Badge variant={badge.variant}>{badge.label}</Badge>
                <span className="flex-1">{alert.message}</span>
                <span className="text-xs text-muted-foreground">
                  Due: {formatAlertDueDate(alert.due_date)}
                </span>
              </div>
            );
          })}
      </CardContent>
    </Card>
  );
}