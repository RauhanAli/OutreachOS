"use client";

import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, ExternalLink, FileSearch } from "lucide-react";
import Link from "next/link";
import { use, useState } from "react";

import { ResearchDialog } from "@/components/app/bulk-actions";
import { DemoBadge, EmailStatusBadge, EmptyState, ErrorState, LoadingRows, ScorePill, StatusBadge } from "@/components/app/common";
import { ResearchView } from "@/components/app/research/research-view";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { api } from "@/lib/api";
import { fmtDate, fmtMoney, fmtNumber, humanize, timeAgo } from "@/lib/format";
import { useSession } from "@/lib/session";
import type { Company } from "@/lib/types";

export default function CompanyPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const { workspaceId, can } = useSession();
  const q = useQuery({ queryKey: ["company", workspaceId, id], queryFn: () => api<Company>(`/companies/${id}`) });
  const [research, setResearch] = useState(false);

  if (q.isLoading) return <LoadingRows rows={8} />;
  if (q.isError || !q.data) return <ErrorState error={q.error} retry={() => q.refetch()} />;
  const c = q.data;
  const prov = Array.isArray(c.provenance) ? c.provenance : [];

  const facts: [string, React.ReactNode][] = [
    ["Industry", c.industry ?? "—"],
    ["Employees", fmtNumber(c.employee_count)],
    ["Annual revenue", c.annual_revenue_usd ? fmtMoney(c.annual_revenue_usd * 100) : "—"],
    ["Location", [c.city, c.country].filter(Boolean).join(", ") || "—"],
    ["Website", c.website ? <a href={c.website} target="_blank" rel="noreferrer noopener" className="inline-flex items-center gap-1 hover:underline">{c.domain}<ExternalLink className="size-3" /></a> : "—"],
    ["LinkedIn", c.linkedin_url ? <a href={c.linkedin_url} target="_blank" rel="noreferrer noopener" className="hover:underline">Profile</a> : "—"],
  ];

  return (
    <>
      <Link href="/app/companies" className="mb-4 inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
        <ArrowLeft className="size-4" /> Companies
      </Link>
      <div className="mb-6 flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div>
          <div className="flex items-center gap-2">
            <h1 className="text-2xl font-semibold tracking-tight">{c.name}</h1>
            {c.is_demo && <DemoBadge />}
          </div>
          {c.description && <p className="mt-1 max-w-2xl text-sm text-muted-foreground">{c.description}</p>}
        </div>
        {can("member") && <Button onClick={() => setResearch(true)}><FileSearch /> {c.research ? "Re-research" : "Research"} & qualify</Button>}
      </div>

      <div className="grid gap-6 lg:grid-cols-[1fr_320px]">
        <div className="space-y-6">
          <Card>
            <CardHeader>
              <CardTitle>AI research</CardTitle>
              <CardDescription>Signals are kept only when their quote is found in the cited source.</CardDescription>
            </CardHeader>
            <CardContent>
              {c.research ? <ResearchView research={c.research} /> : (
                <EmptyState icon={FileSearch} title="Not researched yet" description="Run research to collect evidence and score this company's contacts." />
              )}
            </CardContent>
          </Card>
          <Card className="pb-0">
            <CardHeader><CardTitle>Contacts ({c.contacts?.length ?? 0})</CardTitle></CardHeader>
            {c.contacts?.length ? (
              <Table>
                <TableHeader>
                  <TableRow><TableHead>Name</TableHead><TableHead>Email</TableHead><TableHead>Status</TableHead><TableHead>Score</TableHead></TableRow>
                </TableHeader>
                <TableBody>
                  {c.contacts.map((p) => (
                    <TableRow key={p.id}>
                      <TableCell>
                        <Link href={`/app/contacts/${p.id}`} className="font-medium hover:underline">{p.full_name}</Link>
                        <div className="text-xs text-muted-foreground">{p.title}</div>
                      </TableCell>
                      <TableCell><div className="text-sm">{p.email ?? "—"}</div><EmailStatusBadge status={p.email_status} /></TableCell>
                      <TableCell><StatusBadge status={p.status} /></TableCell>
                      <TableCell><ScorePill score={p.latest_score} /></TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            ) : <CardContent className="pb-4 text-sm text-muted-foreground">No contacts at this company.</CardContent>}
          </Card>
        </div>
        <div className="space-y-4">
          <Card size="sm">
            <CardHeader><CardTitle>Firmographics</CardTitle></CardHeader>
            <CardContent>
              <dl className="space-y-2 text-sm">
                {facts.map(([k, v]) => (
                  <div key={k} className="flex justify-between gap-3"><dt className="text-muted-foreground">{k}</dt><dd className="text-right">{v}</dd></div>
                ))}
              </dl>
            </CardContent>
          </Card>
          <Card size="sm">
            <CardHeader>
              <CardTitle>Data provenance</CardTitle>
              <CardDescription>Where each field came from.</CardDescription>
            </CardHeader>
            <CardContent className="space-y-2 text-xs">
              {prov.length ? prov.map((p, i) => (
                <div key={i} className="rounded-md bg-muted/50 p-2">
                  <p className="font-medium">{humanize(p.provider)}{p.fetched_at && <span className="font-normal text-muted-foreground"> · {fmtDate(p.fetched_at)}</span>}</p>
                  {p.fields && <p className="mt-0.5 text-muted-foreground">{p.fields.join(", ")}</p>}
                </div>
              )) : <p className="text-muted-foreground">No provenance recorded.</p>}
              <p className="text-muted-foreground">Added {timeAgo(c.created_at)}</p>
            </CardContent>
          </Card>
          {c.research_history && c.research_history.length > 1 && (
            <Card size="sm">
              <CardHeader><CardTitle>Research history</CardTitle></CardHeader>
              <CardContent className="space-y-1.5 text-sm">
                {c.research_history.map((r) => (
                  <div key={r.id} className="flex items-center justify-between"><span className="text-muted-foreground">{fmtDate(r.created_at)}</span><StatusBadge status={r.status} /></div>
                ))}
              </CardContent>
            </Card>
          )}
        </div>
      </div>
      {research && <ResearchDialog open onOpenChange={(o) => { setResearch(o); if (!o) q.refetch(); }} companyIds={[c.id]} />}
    </>
  );
}
