import {
  CreditCard,
  FileText,
  HandCoins,
  Inbox,
  KeyRound,
  LayoutDashboard,
  Landmark,
  LogOut,
  TrendingUp,
  Wallet,
} from "lucide-react";
import { NavLink, Outlet, useLocation } from "react-router-dom";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api";
import { useAsyncData } from "@/lib/hooks";
import { cn } from "@/lib/utils";
import type { User } from "@/types";

interface HealthResponse {
  status: string;
  mode: "paper" | "live" | "off";
}

const MODE_LABELS: Record<string, string> = {
  paper: "Paper mode",
  live: "Live mode",
  off: "Engine off",
};

const MODE_BADGE_VARIANTS: Record<string, "warning" | "secondary" | "outline"> = {
  paper: "secondary",
  live: "warning",
  off: "outline",
};

const MODE_SHORT_LABELS: Record<string, string> = {
  paper: "Paper",
  live: "Live",
  off: "Off",
};

const NAV_ITEMS = [
  {
    section: "overall",
    label: "Overall",
    description: "Combined flows & standing",
    icon: LayoutDashboard,
    defaultTab: "report",
  },
  {
    section: "investments",
    label: "Investments",
    description: "Portfolio, scorecard & projections",
    icon: TrendingUp,
    defaultTab: "report",
  },
  {
    section: "incomes",
    label: "Incomes",
    description: "Income & recurring schedules",
    icon: Wallet,
    defaultTab: "report",
  },
  {
    section: "payments",
    label: "Payments",
    description: "Outflows & commitments",
    icon: CreditCard,
    defaultTab: "report",
  },
  {
    section: "loans",
    label: "Loans",
    description: "Debt balances & payoff plans",
    icon: HandCoins,
    defaultTab: "report",
  },
  {
    section: "banking",
    label: "Banking",
    description: "Accounts, transfers & reconciliation",
    icon: Landmark,
    defaultTab: "report",
  },
  {
    section: "imports",
    label: "Imports",
    description: "Upload, review & history",
    icon: Inbox,
    defaultTab: "inbox",
  },
  {
    section: "tax",
    label: "Tax",
    description: "Tax center & W-2 records",
    icon: FileText,
    defaultTab: "report",
  },
] as const;

export function AppShell({
  user,
  onLogout,
  onPasswordChange,
}: {
  user: User;
  onLogout: () => void;
  /** Opens the change-password panel (when provided). */
  onPasswordChange?: () => void;
}) {
  const health = useAsyncData(
    () => api.get<HealthResponse>("/api/health"),
    [],
  );
  const mode = health.data?.mode;
  const { pathname } = useLocation();
  const isSectionActive = (section: string) =>
    pathname === `/${section}` || pathname.startsWith(`/${section}/`);

  return (
    <div className="min-h-screen lg:grid lg:grid-cols-[256px_minmax(0,1fr)]">
      <aside className="sticky top-0 hidden h-screen flex-col justify-between bg-sidebar p-4 text-sidebar-foreground lg:flex">
        <div className="space-y-6">
          <div className="flex items-center gap-3 px-2 py-1">
            <span className="flex size-9 items-center justify-center rounded-lg bg-white/10">
              <Landmark className="size-5" />
            </span>
            <div>
              <p className="font-semibold leading-tight">Micro-Allocator</p>
              <p className="text-xs text-sidebar-muted">Finance workspace</p>
            </div>
          </div>
          <nav className="space-y-1" aria-label="Primary navigation">
            {NAV_ITEMS.map((item) => {
              const Icon = item.icon;
              return (
                <NavLink
                  key={item.section}
                  to={`/${item.section}/${item.defaultTab}`}
                  className={({ isActive }) =>
                    cn(
                      "flex items-start gap-3 rounded-lg px-3 py-2.5 text-sm transition-colors",
                      isActive || isSectionActive(item.section)
                        ? "bg-sidebar-accent text-sidebar-foreground"
                        : "text-sidebar-muted hover:bg-sidebar-accent/60 hover:text-sidebar-foreground",
                    )
                  }
                >
                  <Icon className="mt-0.5 size-4 shrink-0" />
                  <span>
                    <span className="block font-medium">{item.label}</span>
                    <span className="block text-xs text-sidebar-muted">
                      {item.description}
                    </span>
                  </span>
                </NavLink>
              );
            })}
          </nav>
        </div>
        <div className="space-y-3 rounded-lg bg-white/5 p-3 text-xs text-sidebar-muted">
          <div className="flex items-center justify-between gap-2">
            <span>Mode</span>
            <Badge
              variant={
                MODE_BADGE_VARIANTS[mode ?? ""] ??
                (mode === "live" ? "warning" : "secondary")
              }
            >
              {MODE_SHORT_LABELS[mode ?? ""] ?? "Paper"}
            </Badge>
          </div>
          <p className="truncate" title={user.username}>
            Signed in as {user.username || "owner"}
          </p>
          {onPasswordChange === undefined ? null : (
            <Button
              type="button"
              variant="secondary"
              size="sm"
              className="w-full"
              onClick={onPasswordChange}
            >
              <KeyRound className="size-4" />
              Change password
            </Button>
          )}
          <Button
            type="button"
            variant="secondary"
            size="sm"
            className="w-full"
            onClick={onLogout}
          >
            <LogOut className="size-4" />
            Sign out
          </Button>
        </div>
      </aside>

      <div className="min-w-0">
        <header className="sticky top-0 z-20 flex items-center justify-between gap-3 border-b bg-background/95 px-4 py-3 backdrop-blur md:px-8">
          <div className="flex items-center gap-2 lg:hidden">
            <Landmark className="size-5" />
            <span className="font-semibold">Micro-Allocator</span>
          </div>
          <p className="hidden text-sm text-muted-foreground lg:block">
            Deterministic ledger · projections are estimates, not guarantees
          </p>
          <div className="flex items-center gap-2">
            <Badge
              variant={
                MODE_BADGE_VARIANTS[mode ?? ""] ??
                (mode === "live" ? "warning" : "secondary")
              }
            >
              {MODE_LABELS[mode ?? ""] ?? "Paper mode"}
            </Badge>
            {onPasswordChange !== undefined && (
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="lg:hidden"
                onClick={onPasswordChange}
                aria-label="Change password"
              >
                <KeyRound className="size-4" />
              </Button>
            )}
            <Button
              type="button"
              variant="outline"
              size="sm"
              className="lg:hidden"
              onClick={onLogout}
              aria-label="Sign out"
            >
              <LogOut className="size-4" />
            </Button>
          </div>
        </header>

        <nav
          className="flex gap-1 overflow-x-auto border-b px-3 py-2 lg:hidden"
          aria-label="Primary navigation"
        >
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            return (
              <NavLink
                key={item.section}
                to={`/${item.section}/${item.defaultTab}`}
                className={({ isActive }) =>
                  cn(
                    "flex shrink-0 items-center gap-1.5 rounded-md px-3 py-1.5 text-sm",
                    isActive || isSectionActive(item.section)
                      ? "bg-primary text-primary-foreground"
                      : "text-muted-foreground hover:bg-accent",
                  )
                }
              >
                <Icon className="size-4" />
                {item.label}
              </NavLink>
            );
          })}
        </nav>

        <main className="mx-auto w-full max-w-[1600px] p-4 md:p-8">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
