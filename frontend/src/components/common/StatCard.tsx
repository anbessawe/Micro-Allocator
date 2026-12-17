import type { ReactNode } from "react";

import { Card, CardContent } from "@/components/ui/card";
import { cn } from "@/lib/utils";

const TONE_STYLES: Record<string, string> = {
  neutral: "",
  positive: "text-emerald-700",
  negative: "text-red-700",
  warning: "text-amber-700",
};

export interface StatCardProps {
  label: string;
  value: string;
  hint?: ReactNode;
  icon?: ReactNode;
  tone?: "neutral" | "positive" | "negative" | "warning";
}

export function StatCard({
  label,
  value,
  hint,
  icon,
  tone = "neutral",
}: StatCardProps) {
  return (
    <Card className="gap-3 py-4">
      <CardContent className="space-y-1 px-4">
        <div className="flex items-center justify-between gap-2">
          <p className="text-xs font-medium uppercase tracking-wide text-muted-foreground">
            {label}
          </p>
          {icon && <span className="text-muted-foreground">{icon}</span>}
        </div>
        <p
          className={cn(
            "font-mono text-2xl font-semibold tracking-tight",
            TONE_STYLES[tone],
          )}
        >
          {value}
        </p>
        {hint && (
          <div className="text-xs text-muted-foreground">{hint}</div>
        )}
      </CardContent>
    </Card>
  );
}
