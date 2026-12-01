"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useState } from "react";

import { AuthCard, FormError } from "@/components/auth/form-bits";
import { Button } from "@/components/ui/button";
import { api, errorMessage, setWorkspaceId } from "@/lib/api";
import { useMe } from "@/lib/session";
import type { Session } from "@/lib/types";

export function AcceptInvite() {
  const token = useSearchParams().get("token") ?? "";
  const router = useRouter();
  const me = useMe();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const back = encodeURIComponent(`/accept-invite?token=${token}`);

  async function accept() {
    setBusy(true);
    setError(null);
    try {
      const before = new Set(me.data?.workspaces.map((w) => w.id));
      const s = await api<Session>("/auth/accept-invite", { method: "POST", body: { token }, noWorkspace: true });
      const joined = s.workspaces.find((w) => !before.has(w.id)) ?? s.workspaces[0];
      if (joined) setWorkspaceId(joined.id);
      router.replace("/app");
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  if (!token) return <AuthCard title="Invitation not valid" description="This link is missing its token." />;
  if (me.isLoading) return <AuthCard title="Accept invitation" description="Checking your session…" />;
  if (me.isError || !me.data)
    return (
      <AuthCard title="Join your team on OutreachOS" description="Sign in or create an account with the invited email address, then come back to this link.">
        <div className="space-y-2">
          <Button className="w-full" render={<Link href={`/login?next=${back}`} />}>Sign in</Button>
          <Button className="w-full" variant="outline" render={<Link href={`/register?next=${back}`} />}>Create account</Button>
        </div>
      </AuthCard>
    );

  return (
    <AuthCard title="Join your team" description={<>Signed in as <b>{me.data.user.email}</b>.</>}>
      <div className="space-y-3">
        <FormError message={error} />
        <Button className="w-full" size="lg" onClick={accept} disabled={busy}>
          {busy ? "Joining…" : "Accept invitation"}
        </Button>
      </div>
    </AuthCard>
  );
}
