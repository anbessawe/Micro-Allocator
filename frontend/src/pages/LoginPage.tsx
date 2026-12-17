import { useState, type FormEvent } from "react";
import { Landmark, LineChart, LockKeyhole, ShieldCheck } from "lucide-react";

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { login } from "@/lib/api";
import { safeErrorMessage } from "@/lib/format";
import type { User } from "@/types";

interface LoginPageProps {
  configured: boolean;
  onSuccess: (user: User) => void;
}

export function LoginPage({ configured, onSuccess }: LoginPageProps) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!password) {
      setError("Password is required.");
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      const user = await login(username, password);
      setPassword("");
      onSuccess(user);
    } catch (err) {
      setError(safeErrorMessage(err));
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <main className="grid min-h-screen lg:grid-cols-[1.1fr_1fr]">
      <section className="hidden bg-sidebar text-sidebar-foreground lg:flex lg:flex-col lg:justify-between p-12">
        <div className="flex items-center gap-3 text-lg font-semibold">
          <span className="flex size-10 items-center justify-center rounded-xl bg-white/10">
            <Landmark className="size-5" />
          </span>
          Micro-Allocator
        </div>
        <div className="space-y-8">
          <div>
            <p className="text-sm font-medium uppercase tracking-[0.2em] text-sidebar-muted">
              Deterministic investing workspace
            </p>
            <h1 className="mt-4 max-w-xl text-4xl font-semibold tracking-tight">
              A strict ledger, a risk scorecard, and a financial tracker in one
              calm workspace.
            </h1>
          </div>
          <ul className="space-y-4 text-sm text-sidebar-muted">
            <li className="flex items-start gap-3">
              <ShieldCheck className="mt-0.5 size-5 shrink-0 text-emerald-400" />
              <span>
                Decimal-only accounting with paper/live ledger isolation and
                wash-sale lockouts.
              </span>
            </li>
            <li className="flex items-start gap-3">
              <LineChart className="mt-0.5 size-5 shrink-0 text-sky-400" />
              <span>
                Monthly scorecard against the 10% target and a blind VOO
                benchmark.
              </span>
            </li>
            <li className="flex items-start gap-3">
              <LockKeyhole className="mt-0.5 size-5 shrink-0 text-amber-300" />
              <span>
                Session-cookie authentication with rate limiting and protected
                API routes.
              </span>
            </li>
          </ul>
        </div>
        <p className="text-xs text-sidebar-muted">
          Paper mode is the default. Live trading requires explicit
          configuration.
        </p>
      </section>

      <section className="flex items-center justify-center px-4 py-12 sm:px-8">
        <Card className="w-full max-w-md">
          <CardHeader className="space-y-1">
            <CardTitle className="text-2xl">Sign in</CardTitle>
            <CardDescription>
              Enter your dashboard credentials to continue.
            </CardDescription>
          </CardHeader>
          <CardContent>
            {!configured && (
              <Alert variant="warning" className="mb-5">
                <AlertTitle>Sign-in not configured</AlertTitle>
                <AlertDescription>
                  Set <code>APP_PASSWORD_HASH</code> in the server environment
                  before signing in. Generate one with{" "}
                  <code>python -m ops.security</code>.
                </AlertDescription>
              </Alert>
            )}
            {error && (
              <Alert variant="destructive" className="mb-5">
                <AlertTitle>Could not sign in</AlertTitle>
                <AlertDescription>{error}</AlertDescription>
              </Alert>
            )}
            <form onSubmit={handleSubmit} className="space-y-4">
              <div className="space-y-2">
                <Label htmlFor="username">Username</Label>
                <Input
                  id="username"
                  name="username"
                  autoComplete="username"
                  placeholder="Owner"
                  value={username}
                  onChange={(event) => setUsername(event.target.value)}
                  disabled={!configured || submitting}
                />
              </div>
              <div className="space-y-2">
                <Label htmlFor="password">Password</Label>
                <Input
                  id="password"
                  name="password"
                  type="password"
                  autoComplete="current-password"
                  value={password}
                  onChange={(event) => setPassword(event.target.value)}
                  disabled={!configured || submitting}
                />
              </div>
              <Button
                type="submit"
                className="w-full"
                disabled={!configured || submitting}
              >
                {submitting ? "Signing in…" : "Sign in"}
              </Button>
            </form>
          </CardContent>
        </Card>
      </section>
    </main>
  );
}
