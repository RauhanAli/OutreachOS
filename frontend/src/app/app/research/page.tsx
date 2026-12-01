"use client";

import { useQuery } from "@tanstack/react-query";
import { FileSearch } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";

import { DemoBadge, EmptyState, ErrorState, LoadingRows, PageHeader, SimulatedBadge, StatusBadge } from "@/components/app/common";
import { BusinessProfilePanel } from "@/components/app/research/business-profile";
import { ResearchView } from "@/components/app/research/research-view";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { api } from "@/lib/api";
import { fmtDateTime, fmtNumber, fmtUsd, timeAgo } from "@/lib/format";
import { useSession } from "@/lib/session";
import type { AgentRunRow, Research } from "@/lib/types";
import { cn } from "@/lib/utils";

function ResearchFeed() {
  const { workspaceId } = useSession();
  const q = useQuery({ queryKey: ["research", workspaceId], queryFn: () => api<Research[]>("/research", { query: { limit: 100 } }) });
  const [selected, setSelected] = useState<string | null>(null);
  if (q.isLoading) return <LoadingRows />;
  if (q.isError) return <ErrorState error={q.error} retry={() => q.refetch()} />;
  if (!q.data?.length)
    return (
      <EmptyState
        icon={FileSearch}
        title="No research yet"
        description="Select contacts or companies and run “Research & qualify”. Each run gathers sources, extracts evidence and scores the lead."
        action={<Button render={<Link href="/app/contacts" />}>Go to contacts</Button>}
      />
    );
  const current = q.data.find((r) => r.id === selected) ?? q.data[0];
  return (
    <div className="grid gap-4 lg:grid-cols-[340px_1fr]">
      <div className="max-h-[70vh] space-y-1 overflow-y-auto rounded-xl border p-1.5">
        {q.data.map((r) => (
          <button
            key={r.id}
            onClick={() => setSelected(r.id)}
            className={cn("w-full rounded-lg px-3 py-2 text-left hover:bg-muted", current.id === r.id && "bg-muted")}
          >
            <div className="flex items-center justify-between gap-2">
              <span className="truncate text-sm font-medium">{r.company_name}</span>
              <span className="shrink-0 text-xs text-muted-foreground">{timeAgo(r.created_at)}</span>
            </div>
            <div className="mt-1 flex items-center gap-1.5">
              <StatusBadge status={r.status} />
              <span className="text-xs text-muted-foreground">{r.signals?.length ?? 0} signals</span>
              {r.is_demo && <DemoBadge />}
              {r.simulated && <SimulatedBadge />}
            </div>
          </button>
        ))}
      </div>
      <Card>
        <CardContent>
          <div className="mb-4 flex items-center justify-between">
            <h3 className="font-semibold">{current.company_name}</h3>
            <Button variant="outline" size="sm" render={<Link href={`/app/companies/${current.company_id}`} />}>Open company</Button>
          </div>
          <ResearchView research={current} />
        </CardContent>
      </Card>
    </div>
  );
}

function AgentRuns() {
  const { workspaceId } = useSession();
  const q = useQuery({ queryKey: ["agent-runs", workspaceId], queryFn: () => api<AgentRunRow[]>("/agent-runs", { query: { limit: 100 } }) });
  if (q.isLoading) return <LoadingRows />;
  if (q.isError) return <ErrorState error={q.error} retry={() => q.refetch()} />;
  if (!q.data?.length) return <EmptyState title="No agent runs yet" description="Every AI call is logged here with tokens, cost and latency." />;
  return (
    <Card className="py-0">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Agent</TableHead>
            <TableHead>Status</TableHead>
            <TableHead>Model · prompt</TableHead>
            <TableHead className="text-right">Tokens in/out</TableHead>
            <TableHead className="text-right">Cost</TableHead>
            <TableHead className="text-right">Latency</TableHead>
            <TableHead>Started</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {q.data.map((r) => (
            <TableRow key={r.id}>
              <TableCell className="font-medium">{r.agent}</TableCell>
              <TableCell>
                <div className="flex items-center gap-1.5">
                  <StatusBadge status={r.status} />
                  {r.simulated && <SimulatedBadge />}
                  {r.attempts > 1 && <span className="text-xs text-muted-foreground">{r.attempts} attempts</span>}
                </div>
                {r.error && <p className="mt-1 max-w-xs truncate text-xs text-destructive" title={r.error}>{r.error}</p>}
              </TableCell>
              <TableCell className="text-xs text-muted-foreground">{r.model} · {r.prompt_version}</TableCell>
              <TableCell className="text-right tabular-nums">{fmtNumber(r.input_tokens)} / {fmtNumber(r.output_tokens)}</TableCell>
              <TableCell className="text-right tabular-nums">{fmtUsd(r.cost_usd, 4)}</TableCell>
              <TableCell className="text-right tabular-nums">{(r.latency_ms / 1000).toFixed(1)}s</TableCell>
              <TableCell className="text-xs text-muted-foreground">{fmtDateTime(r.started_at)}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </Card>
  );
}

function ResearchPageInner() {
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const { can } = useSession();
  const tab = params.get("tab") ?? "profile";
  return (
    <>
      <PageHeader title="AI Research" description="Your business profile, evidence-backed company research, and a log of every AI agent run." />
      <Tabs value={tab} onValueChange={(v) => router.replace(`${pathname}?tab=${v}`)}>
        <TabsList className="mb-4">
          <TabsTrigger value="profile">Business profile</TabsTrigger>
          <TabsTrigger value="companies">Company research</TabsTrigger>
          {can("admin") && <TabsTrigger value="runs">Agent runs</TabsTrigger>}
        </TabsList>
        <TabsContent value="profile"><BusinessProfilePanel welcome={params.get("welcome") === "1"} /></TabsContent>
        <TabsContent value="companies"><ResearchFeed /></TabsContent>
        {can("admin") && <TabsContent value="runs"><AgentRuns /></TabsContent>}
      </Tabs>
    </>
  );
}

export default function ResearchPage() {
  return (
    <Suspense>
      <ResearchPageInner />
    </Suspense>
  );
}
