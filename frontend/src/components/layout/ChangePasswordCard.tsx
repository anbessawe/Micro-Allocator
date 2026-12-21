import { useState, type FormEvent } from "react";
import { KeyRound } from "lucide-react";
import { toast } from "sonner";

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
import { api } from "@/lib/api";
import { safeErrorMessage } from "@/lib/format";
import type { User } from "@/types";

/**
 * The UI change-password card (user request, 2026-12-21): current + new +
 * confirm, posted to ``POST /api/auth/password``. The backend validates the
 * 12-character minimum and the confirm match; this component only guards
 * the empty-submit case and renders the server's error detail. On success
 * the parent refreshes its session state (the password hash now lives in
 * kv_state, overriding the env ``APP_PASSWORD_HASH``).
 */
export function ChangePasswordCard({
  onDone,
}: {
  /** Called after a successful change so the parent can refresh /me. */
  onDone: (user: User) => void;
}) {
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!current || !next || !confirm) {
      setError("All three fields are required.");
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      const user = await api.post<User>("/api/auth/password", {
        current_password: current,
        new_password: next,
        confirm_password: confirm,
      });
      setCurrent("");
      setNext("");
      setConfirm("");
      toast.success("Password updated.");
      onDone(user);
    } catch (err) {
      setError(safeErrorMessage(err));
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <KeyRound className="size-4" />
          Change password
        </CardTitle>
        <CardDescription>
          Sets the dashboard password from the UI — it overrides the
          configured ``APP_PASSWORD_HASH`` from then on.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <form className="space-y-3" onSubmit={handleSubmit}>
          {error !== null && (
            <Alert variant="destructive">
              <AlertTitle>Password not changed</AlertTitle>
              <AlertDescription>{error}</AlertDescription>
            </Alert>
          )}
          <div className="space-y-1.5">
            <Label htmlFor="password-current">Current password</Label>
            <Input
              id="password-current"
              type="password"
              autoComplete="current-password"
              value={current}
              onChange={(event) => setCurrent(event.target.value)}
              disabled={submitting}
            />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="password-new">New password</Label>
            <Input
              id="password-new"
              type="password"
              autoComplete="new-password"
              value={next}
              onChange={(event) => setNext(event.target.value)}
              disabled={submitting}
            />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="password-confirm">Confirm new password</Label>
            <Input
              id="password-confirm"
              type="password"
              autoComplete="new-password"
              value={confirm}
              onChange={(event) => setConfirm(event.target.value)}
              disabled={submitting}
            />
          </div>
          <Button type="submit" disabled={submitting}>
            {submitting ? "Saving…" : "Update password"}
          </Button>
        </form>
      </CardContent>
    </Card>
  );
}