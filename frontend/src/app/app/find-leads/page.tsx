"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Archive, CheckCircle2, Pencil, Plus, Search, Sparkles, Target } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { toast } from "sonner";

import {
  AiBadge, DemoBadge, EmptyState, ErrorState, Field, JobProgress, LoadingRows, NativeSelect, PageHeader,
  SimulatedBadge, StatusBadge, TagList,
} from "@/components/app/common";
import { IcpEditor } from "@/components/app/icp-editor";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Textarea } from "@/components/ui/textarea";
import { api, errorMessage } from "@/lib/api";
import { fmtDateTime, fmtNumber, fmtPercent } from "@/lib/format";
import { useJob } from "@/lib/hooks";
import { useSession } from "@/lib/session";
import type { BusinessProfile, DiscoveryRun, ICP, Job } from "@/lib/types";

function IcpCard({ icp, onEdit }: { icp: ICP; onEdit: () => void }) {
  const qc = useQueryClient();
  const { workspaceId, can } = useSession();
  async function act(path: string, method = "POST", msg?: string) {
    try {
      await api(path, { method });
      qc.invalidateQueries({ queryKey: ["icps", workspaceId] });
      qc.invalidateQueries({ queryKey: ["setup", workspaceId] });
      if (msg) toast.success(msg);
    } catch (e) {
      toast.error(errorMessage(e));
    }
  }
  return (
    <Card>
      <CardHeader>
        <div className="flex flex-wrap items-center gap-2">
          <CardTitle>{icp.name}</CardTitle>
          <StatusBadge status={icp.status} />
          {icp.generated_by_ai && <AiBadge />}
          {icp.simulated && <SimulatedBadge />}
        </div>
        {icp.description && <CardDescription>{icp.description}</CardDescription>}
      </CardHeader>
      <CardContent className="space-y-3 text-sm">
        <div className="grid gap-3 sm:grid-cols-2">
          <div><p className="mb-1 text-xs text-muted-foreground">Industries</p><TagList items={icp.industries} max={6} /></div>
          <div><p className="mb-1 text-xs text-muted-foreground">Job titles</p><TagList items={icp.job_titles} max={6} /></div>
          <div><p className="mb-1 text-xs text-muted-foreground">Company size</p><TagList items={icp.company_sizes} /></div>
          <div><p className="mb-1 text-xs text-muted-foreground">Countries</p><TagList items={icp.countries} max={6} /></div>
        </div>
        {icp.buying_signals?.length > 0 && (
          <div><p className="mb-1 text-xs text-muted-foreground">Buying signals</p><TagList items={icp.buying_signals} max={5} /></div>
        )}
        {icp.rationale && (
          <p className="rounded-md bg-muted/50 p-2.5 text-xs text-muted-foreground">
            <b className="font-medium text-foreground">Why this ICP: </b>{icp.rationale}
            {icp.confidence !== null && <> · confidence {fmtPercent(icp.confidence, 0)} (AI assessment)</>}
          </p>
        )}
        {can("member") && (
          <div className="flex flex-wrap gap-2 pt-1">
            {icp.status !== "approved" && (
              <Button size="sm" onClick={() => act(`/icps/${icp.id}/approve`, "POST", "ICP approved")}>
                <CheckCircle2 /> Approve
              </Button>
            )}
            <Button size="sm" variant="outline" onClick={onEdit}><Pencil /> Edit</Button>
            <Button size="sm" variant="ghost" onClick={() => act(`/icps/${icp.id}`, "DELETE", "ICP archived")}><Archive /> Archive</Button>
          </div>
        )}
      </CardContent>
    </Card>
  );
}

function Discovery({ icps }: { icps: ICP[] }) {
  const qc = useQueryClient();
  const { workspaceId, can } = useSession();
  const approved = icps.filter((i) => i.status === "approved");
  const providers = useQuery({
    queryKey: ["providers", workspaceId],
    queryFn: () => api<{ providers: { key: string; label: string; configured: boolean; is_demo: boolean }[]; remaining_leads_this_month: number }>("/discovery/providers"),
  });
  const runs = useQuery({ queryKey: ["discovery-runs", workspaceId], queryFn: () => api<DiscoveryRun[]>("/discovery/runs") });
  const [icpId, setIcpId] = useState("");
  const [provider, setProvider] = useState("");
  const [max, setMax] = useState(25);
  const [jobId, setJobId] = useState<string | null>(null);
  const job = useJob(jobId, {
    onDone: (j) => {
      const r = j.result as { contacts_created?: number; duplicates_skipped?: number } | null;
      toast.success(`Discovery finished: ${r?.contacts_created ?? 0} new contacts${r?.duplicates_skipped ? `, ${r.duplicates_skipped} duplicates skipped` : ""}`);
      qc.invalidateQueries({ queryKey: ["discovery-runs", workspaceId] });
      qc.invalidateQueries({ queryKey: ["contacts"] });
      qc.invalidateQueries({ queryKey: ["setup", workspaceId] });
    },
    onError: (j) => {
      toast.error(j.error ?? "Discovery failed");
      qc.invalidateQueries({ queryKey: ["discovery-runs", workspaceId] });
    },
  });

  const selProvider = provider || providers.data?.providers.find((p) => p.configured)?.key || "";
  const selIcp = icpId || approved[0]?.id || "";
  const p = providers.data?.providers.find((x) => x.key === selProvider);

  async function start() {
    try {
      const r = await api<{ job: Job }>("/discovery/runs", { method: "POST", body: { icp_id: selIcp, provider: selProvider, max_contacts: max } });
      setJobId(r.job.id);
      qc.invalidateQueries({ queryKey: ["discovery-runs", workspaceId] });
    } catch (e) {
      toast.error(errorMessage(e));
    }
  }

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <CardTitle>Discover leads</CardTitle>
          <CardDescription>
            Search a licensed data provider using an approved ICP. Duplicates are merged and every field keeps its source.
            {providers.data && <> Remaining this month: <b>{fmtNumber(providers.data.remaining_leads_this_month)}</b> leads.</>}
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          {!approved.length ? (
            <p className="text-sm text-muted-foreground">Approve an ICP above to start discovering leads.</p>
          ) : (
            <>
              <div className="grid gap-4 sm:grid-cols-[1fr_1fr_140px_auto] sm:items-end">
                <Field label="ICP">
                  <NativeSelect value={selIcp} onChange={(e) => setIcpId(e.target.value)}>
                    {approved.map((i) => <option key={i.id} value={i.id}>{i.name}</option>)}
                  </NativeSelect>
                </Field>
                <Field label="Data provider">
                  <NativeSelect value={selProvider} onChange={(e) => setProvider(e.target.value)}>
                    {providers.data?.providers.map((x) => (
                      <option key={x.key} value={x.key} disabled={!x.configured}>
                        {x.label}{!x.configured ? " — not connected" : ""}
                      </option>
                    ))}
                  </NativeSelect>
                </Field>
                <Field label="Max contacts">
                  <Input type="number" min={1} max={200} value={max} onChange={(e) => setMax(Math.max(1, Math.min(200, Number(e.target.value) || 1)))} />
                </Field>
                <Button onClick={start} disabled={!can("member") || !selIcp || !p?.configured || (!!jobId && job?.status !== "succeeded" && job?.status !== "failed")}>
                  <Search /> Find leads
                </Button>
              </div>
              {p?.is_demo && (
                <Alert>
                  <AlertTitle>Demo data</AlertTitle>
                  <AlertDescription>
                    The demo provider returns fictional companies on reserved <code>.example</code> domains so you can try the workflow. They are labelled
                    “Demo” everywhere and can never be emailed through a real provider.
                  </AlertDescription>
                </Alert>
              )}
              {providers.data && !providers.data.providers.some((x) => x.configured && !x.is_demo) && (
                <p className="text-sm text-muted-foreground">
                  To find real leads, <Link className="font-medium text-foreground underline" href="/app/integrations">connect Apollo.io</Link>.
                </p>
              )}
            </>
          )}
          {jobId && <JobProgress job={job} label="Discovering leads" />}
        </CardContent>
      </Card>

      <Card className="py-0">
        <CardHeader className="pt-4"><CardTitle>Recent discovery runs</CardTitle></CardHeader>
        {runs.isLoading ? <CardContent className="pb-4"><LoadingRows rows={3} /></CardContent> : !runs.data?.length ? (
          <CardContent className="pb-4 text-sm text-muted-foreground">No runs yet.</CardContent>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Started</TableHead><TableHead>Provider</TableHead><TableHead>ICP</TableHead><TableHead>Status</TableHead>
                <TableHead className="text-right">Found</TableHead><TableHead className="text-right">New contacts</TableHead>
                <TableHead className="text-right">New companies</TableHead><TableHead className="text-right">Duplicates</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {runs.data.map((r) => (
                <TableRow key={r.id}>
                  <TableCell className="text-muted-foreground">{fmtDateTime(r.created_at)}</TableCell>
                  <TableCell><div className="flex items-center gap-1.5">{r.provider}{r.is_demo && <DemoBadge />}</div></TableCell>
                  <TableCell>{icps.find((i) => i.id === r.icp_id)?.name ?? "—"}</TableCell>
                  <TableCell>
                    <StatusBadge status={r.status} />
                    {r.error && <p className="mt-1 max-w-xs truncate text-xs text-destructive" title={r.error}>{r.error}</p>}
                  </TableCell>
                  <TableCell className="text-right tabular-nums">{r.contacts_found}</TableCell>
                  <TableCell className="text-right tabular-nums">{r.contacts_created}</TableCell>
                  <TableCell className="text-right tabular-nums">{r.companies_created}</TableCell>
                  <TableCell className="text-right tabular-nums">{r.duplicates_skipped}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </Card>
    </div>
  );
}

export default function FindLeadsPage() {
  const qc = useQueryClient();
  const { workspaceId, can } = useSession();
  const profile = useQuery({ queryKey: ["profile", workspaceId], queryFn: () => api<BusinessProfile | null>("/business-profile") });
  const icps = useQuery({ queryKey: ["icps", workspaceId], queryFn: () => api<ICP[]>("/icps") });
  const [editing, setEditing] = useState<ICP | null | "new">(null);
  const [hints, setHints] = useState("");
  const [jobId, setJobId] = useState<string | null>(null);
  const job = useJob(jobId, {
    onDone: () => {
      qc.invalidateQueries({ queryKey: ["icps", workspaceId] });
      toast.success("New ICPs drafted — review and approve them");
      setJobId(null);
    },
    onError: (j) => toast.error(j.error ?? "ICP generation failed"),
  });

  async function generate() {
    try {
      const r = await api<{ job: Job }>("/icps/generate", { method: "POST", body: { hints, count: 2 } });
      setJobId(r.job.id);
    } catch (e) {
      toast.error(errorMessage(e));
    }
  }

  const approvedProfile = profile.data?.status === "approved";

  return (
    <>
      <PageHeader
        title="Find Leads"
        description="Define who you sell to, then discover matching companies and people from licensed data providers."
        actions={can("member") && <Button variant="outline" onClick={() => setEditing("new")}><Plus /> New ICP</Button>}
      />

      {!profile.isLoading && !approvedProfile && (
        <Alert className="mb-6">
          <Target />
          <AlertTitle>Approve your business profile first</AlertTitle>
          <AlertDescription>
            ICPs are generated from your approved business profile.{" "}
            <Link href="/app/research?tab=profile" className="font-medium underline">Set it up</Link>.
          </AlertDescription>
        </Alert>
      )}

      <section className="mb-10 space-y-4">
        <div className="flex items-center justify-between">
          <h2 className="text-lg font-semibold">Ideal Customer Profiles</h2>
        </div>
        {approvedProfile && can("member") && (
          <Card size="sm">
            <CardContent className="flex flex-col gap-3 sm:flex-row sm:items-end">
              <div className="flex-1">
                <Field label="Generate ICPs with AI" hint="Optional: steer the agent, e.g. “focus on mid-market logistics in the UK”.">
                  <Textarea rows={1} value={hints} onChange={(e) => setHints(e.target.value)} placeholder="Hints (optional)" />
                </Field>
              </div>
              <Button onClick={generate} disabled={!!jobId}><Sparkles /> Generate ICPs</Button>
            </CardContent>
          </Card>
        )}
        {jobId && <JobProgress job={job} label="Generating ICPs" />}
        {icps.isLoading ? <LoadingRows rows={3} /> : icps.isError ? <ErrorState error={icps.error} retry={() => icps.refetch()} /> : !icps.data?.length ? (
          <EmptyState icon={Target} title="No ICPs yet" description="Generate ICPs from your business profile or create one manually." />
        ) : (
          <div className="grid gap-4 lg:grid-cols-2">
            {icps.data.map((i) => <IcpCard key={i.id} icp={i} onEdit={() => setEditing(i)} />)}
          </div>
        )}
      </section>

      <section>
        <h2 className="mb-4 text-lg font-semibold">Lead discovery</h2>
        <Discovery icps={icps.data ?? []} />
      </section>

      {editing && (
        <IcpEditor key={editing === "new" ? "new" : editing.id} icp={editing === "new" ? null : editing} open onOpenChange={(o) => !o && setEditing(null)} />
      )}
    </>
  );
}
