"use client";

import Link from "next/link";
import { useState } from "react";

import { AuthCard, FormError } from "@/components/auth/form-bits";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { api, errorMessage } from "@/lib/api";

export default function ForgotPasswordPage() {
  const [email, setEmail] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<{ message: string; dev_reset_link?: string } | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      setDone(await api("/auth/forgot-password", { method: "POST", body: { email }, noWorkspace: true }));
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <AuthCard
      title="Reset your password"
      description="We'll email you a link to choose a new password."
      footer={<Link href="/login" className="font-medium text-foreground hover:underline">Back to sign in</Link>}
    >
      {done ? (
        <div className="space-y-3 text-sm">
          <p>{done.message}</p>
          {done.dev_reset_link && (
            <p className="rounded-md border border-dashed p-3 text-xs text-muted-foreground">
              Development only — no email was sent. <a className="font-medium text-primary underline" href={done.dev_reset_link}>Open reset link</a>
            </p>
          )}
        </div>
      ) : (
        <form onSubmit={submit} className="space-y-4">
          <FormError message={error} />
          <div className="space-y-1.5">
            <Label htmlFor="email">Email</Label>
            <Input id="email" type="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
          </div>
          <Button type="submit" className="w-full" size="lg" disabled={busy}>
            {busy ? "Sending…" : "Send reset link"}
          </Button>
        </form>
      )}
    </AuthCard>
  );
}
