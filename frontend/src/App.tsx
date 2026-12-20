import { useCallback, useEffect, useState } from "react";
import { Navigate, Route, Routes } from "react-router-dom";

import { AppShell } from "@/components/layout/AppShell";
import { ErrorState, LoadingState } from "@/components/common/States";
import { Toaster } from "@/components/ui/sonner";
import { api } from "@/lib/api";
import { safeErrorMessage } from "@/lib/format";
import { IncomesPage } from "@/pages/IncomesPage";
import { InvestmentsPage } from "@/pages/InvestmentsPage";
import { LoginPage } from "@/pages/LoginPage";
import { OverallPage } from "@/pages/OverallPage";
import { PaymentsPage } from "@/pages/PaymentsPage";
import { TaxPage } from "@/pages/TaxPage";
import type { User } from "@/types";

export default function App() {
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);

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
      <LoginPage
        configured={user?.configured ?? true}
        onSuccess={(nextUser) => setUser(nextUser)}
      />
    );
  }

  return (
    <>
      <Routes>
        <Route
          element={
            <AppShell
              user={user}
              onLogout={() => void handleLogout()}
            />
          }
        >
          <Route index element={<Navigate to="/overall/report" replace />} />
          <Route path="overall/:tab" element={<OverallPage />} />
          <Route path="investments/:tab" element={<InvestmentsPage />} />
          <Route path="incomes/:tab" element={<IncomesPage />} />
          <Route path="payments/:tab" element={<PaymentsPage />} />
          <Route path="tax/:tab" element={<TaxPage />} />
          <Route path="*" element={<Navigate to="/overall/report" replace />} />
        </Route>
      </Routes>
      <Toaster position="top-right" />
    </>
  );
}
