import { lazy, useCallback, useEffect, useState, Suspense } from "react";
import { Navigate, Route, Routes } from "react-router-dom";

import { AppShell } from "@/components/layout/AppShell";
import { ChangePasswordCard } from "@/components/layout/ChangePasswordCard";
import { ErrorState, LoadingState } from "@/components/common/States";
import { Toaster } from "@/components/ui/sonner";
import { api } from "@/lib/api";
import { safeErrorMessage } from "@/lib/format";
import type { User } from "@/types";

// Route-level code splitting: each section page (and the login screen)
// becomes its own chunk, fetched on demand instead of shipping one ~1.7 MB
// bundle. The auth guard and redirects below stay in the entry chunk.
const IncomesPage = lazy(() =>
  import("@/pages/IncomesPage").then((module) => ({
    default: module.IncomesPage,
  })),
);
const ImportsPage = lazy(() =>
  import("@/pages/ImportsPage").then((module) => ({
    default: module.ImportsPage,
  })),
);
const BankingPage = lazy(() =>
  import("@/pages/BankingPage").then((module) => ({
    default: module.BankingPage,
  })),
);
const InvestmentsPage = lazy(() =>
  import("@/pages/InvestmentsPage").then((module) => ({
    default: module.InvestmentsPage,
  })),
);
const LoginPage = lazy(() =>
  import("@/pages/LoginPage").then((module) => ({
    default: module.LoginPage,
  })),
);
const LoansPage = lazy(() =>
  import("@/pages/LoansPage").then((module) => ({
    default: module.LoansPage,
  })),
);
const OverallPage = lazy(() =>
  import("@/pages/OverallPage").then((module) => ({
    default: module.OverallPage,
  })),
);
const PaymentsPage = lazy(() =>
  import("@/pages/PaymentsPage").then((module) => ({
    default: module.PaymentsPage,
  })),
);
const TaxPage = lazy(() =>
  import("@/pages/TaxPage").then((module) => ({
    default: module.TaxPage,
  })),
);

export default function App() {
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [passwordPanelOpen, setPasswordPanelOpen] = useState(false);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setLoadError(null);
    api
      .get<User>("/api/auth/me")
      .then((result) => {
        if (active) setUser(result);
      })
      .catch((err: unknown) => {
        if (active) setLoadError(safeErrorMessage(err));
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [reloadKey]);

  useEffect(() => {
    const handleUnauthorized = () => {
      setUser((prev) =>
        prev
          ? { ...prev, authenticated: false, username: "" }
          : {
              authenticated: false,
              username: "",
              configured: true,
            },
      );
    };
    window.addEventListener("micro-allocator:unauthorized", handleUnauthorized);
    return () => {
      window.removeEventListener(
        "micro-allocator:unauthorized",
        handleUnauthorized,
      );
    };
  }, []);

  const handleLogout = useCallback(async () => {
    try {
      await api.post<User>("/api/auth/logout");
    } catch {
      // Even if logout fails, clear the local UI session.
    }
    setUser((prev) =>
      prev
        ? { ...prev, authenticated: false, username: "" }
        : { authenticated: false, username: "", configured: true },
    );
  }, []);

  const handlePasswordChanged = useCallback((nextUser: User) => {
    setUser(nextUser);
    setPasswordPanelOpen(false);
  }, []);

  if (loading) {
    return (
      <div className="flex min-h-screen items-center justify-center p-6">
        <LoadingState label="Checking your session…" />
      </div>
    );
  }

  if (loadError) {
    return (
      <div className="mx-auto flex min-h-screen max-w-lg items-center p-6">
        <ErrorState
          message={loadError}
          onRetry={() => setReloadKey((value) => value + 1)}
        />
      </div>
    );
  }

  if (!user || !user.authenticated) {
    return (
      <Suspense
        fallback={
          <div className="flex min-h-screen items-center justify-center p-6">
            <LoadingState label="Loading sign-in…" />
          </div>
        }
      >
        <LoginPage
          configured={user?.configured ?? true}
          onSuccess={(nextUser) => setUser(nextUser)}
        />
      </Suspense>
    );
  }

  return (
    <>
      {passwordPanelOpen && user !== null && (
        <div className="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-foreground/40 p-4 sm:items-center">
          <div className="w-full max-w-md">
            <ChangePasswordCard onDone={handlePasswordChanged} />
          </div>
        </div>
      )}
      <Suspense
        fallback={
          <div className="flex min-h-screen items-center justify-center p-6">
            <LoadingState label="Loading section…" />
          </div>
        }
      >
        <Routes>
          <Route
            element={
              <AppShell
                user={user}
                onLogout={() => void handleLogout()}
                onPasswordChange={() => setPasswordPanelOpen(true)}
              />
            }
          >
            <Route index element={<Navigate to="/overall/report" replace />} />
            <Route path="overall/:tab" element={<OverallPage />} />
            <Route path="investments/:tab" element={<InvestmentsPage />} />
            <Route path="incomes/:tab" element={<IncomesPage />} />
            <Route path="banking/:tab" element={<BankingPage />} />
            <Route path="imports/:tab" element={<ImportsPage />} />
            <Route path="loans/:tab" element={<LoansPage />} />
            <Route path="payments/:tab" element={<PaymentsPage />} />
            <Route path="tax/:tab" element={<TaxPage />} />
            <Route path="*" element={<Navigate to="/overall/report" replace />} />
          </Route>
        </Routes>
      </Suspense>
      <Toaster position="top-right" />
    </>
  );
}
