"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";

import { api, getWorkspaceId, setWorkspaceId } from "@/lib/api";
import type { Role, Session, Workspace } from "@/lib/types";

interface SessionContextValue {
  session: Session;
  workspace: Workspace | undefined;
  workspaceId: string;
  switchWorkspace: (id: string) => void;
  can: (role: Role) => boolean;
  refetchWorkspace: () => void;
}

const SessionContext = createContext<SessionContextValue | null>(null);
const RANK: Record<Role, number> = { viewer: 0, member: 1, admin: 2, owner: 3 };

export function useMe() {
  return useQuery({
    queryKey: ["me"],
    queryFn: () => api<Session>("/auth/me", { noWorkspace: true }),
    staleTime: 60_000,
  });
}

export function SessionProvider({ session, children }: { session: Session; children: React.ReactNode }) {
  const qc = useQueryClient();
  const [workspaceId, setWs] = useState<string>(() => {
    const stored = getWorkspaceId();
    const valid = session.workspaces.find((w) => w.id === stored);
    return valid?.id ?? session.workspaces[0]?.id ?? "";
  });

  useEffect(() => {
    if (workspaceId) setWorkspaceId(workspaceId);
  }, [workspaceId]);

  const ws = useQuery({
    queryKey: ["workspace", workspaceId],
    queryFn: () => api<Workspace>("/workspace"),
    enabled: !!workspaceId,
    staleTime: 60_000,
  });

  const switchWorkspace = useCallback(
    (id: string) => {
      setWorkspaceId(id);
      setWs(id);
      // Every cached query belongs to the previous workspace: drop them all.
      qc.removeQueries({ predicate: (q) => q.queryKey[0] !== "me" });
    },
    [qc],
  );

  const value = useMemo<SessionContextValue>(() => {
    const role = ws.data?.role ?? session.workspaces.find((w) => w.id === workspaceId)?.role ?? "viewer";
    return {
      session,
      workspace: ws.data,
      workspaceId,
      switchWorkspace,
      can: (r: Role) => RANK[role] >= RANK[r],
      refetchWorkspace: () => void ws.refetch(),
    };
  }, [session, ws, workspaceId, switchWorkspace]);

  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}

export function useSession() {
  const ctx = useContext(SessionContext);
  if (!ctx) throw new Error("useSession must be used inside SessionProvider");
  return ctx;
}
