"use client";

import { Loader2 } from "lucide-react";
import { useEffect } from "react";

import { AppShell } from "@/components/app/shell";
import { SessionProvider, useMe } from "@/lib/session";

export default function AppLayout({ children }: { children: React.ReactNode }) {
  const me = useMe();

  useEffect(() => {
    if (me.isError) {
      const next = encodeURIComponent(window.location.pathname + window.location.search);
      window.location.href = `/login?next=${next}`;
    }
  }, [me.isError]);

  if (!me.data)
    return (
      <div className="flex min-h-screen items-center justify-center">
        <Loader2 className="size-6 animate-spin text-muted-foreground" aria-label="Loading" />
      </div>
    );

  return (
    <SessionProvider session={me.data}>
      <AppShell>{children}</AppShell>
    </SessionProvider>
  );
}
