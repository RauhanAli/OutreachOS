"use client";

import { useQuery } from "@tanstack/react-query";
import { Sparkles } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { BarSeries } from "@/components/app/charts";
import { AiBadge, ErrorState, KindBadge, LoadingRows, PageHeader, SimulatedBadge, StatCard } from "@/components/app/common";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { api, errorMessage } from "@/lib/api";
import { fmtMoney, fmtNumber, fmtPercent, fmtUsd, humanize } from "@/lib/format";
import { useSession } from "@/lib/session";
import type { AnalyticsOverview, Metric } from "@/lib/types";

interface Insights {
  headline: string;
  insights: { title: string; detail: string; metric_keys: string[] }[];
  recommended_actions: string[];
  simulated: boolean;
}

const RANGES = [7, 30, 90];

function fmtMetric(key: string, m: Metric) {
  if (key.endsWith("_rate")) return fmtPercent(m.value);
  if (key.endsWith("_cents")) return fmtMoney(m.value);
  if (key.endsWith("_usd")) return fmtUsd(m.value, key === "ai_spend_usd" ? 2 : 4);
  return fmtNumber(m.value);
}

export default function AnalyticsPage() {
  const { workspaceId, can } = useSession();
  const [days, setDays] = useState(30);
  const [insights, setInsights] = useState<Insights | null>(null);
  const [loadingInsights, setLoadingInsights] = useState(false);
  const q = useQuery({ queryKey: ["analytics", workspaceId, days], queryFn: () => api<AnalyticsOverview>("/analytics/overview", { query: { days } }) });

  async function brief() {
    setLoadingInsights(true);
    try {
      setInsights(await api<Insights>("/analytics/insights", { method: "POST", query: { days: Math.max(7, days) } }));
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setLoadingInsights(false);
    }
  }

  const m = q.data?.metrics;
  const sim = q.data?.simulated_activity;

  return (
    <>
      <PageHeader
        title="Analytics"
        description="Measured numbers are counted from recorded events. Estimates are labelled. Simulated and demo activity is always excluded."
        actions={
          <div className="flex gap-1 rounded-lg border p-0.5">
            {RANGES.map((d) => (
              <Button key={d} size="sm" variant={days === d ? "secondary" : "ghost"} onClick={() => { setDays(d); setInsights(null); }}>{d}d</Button>
            ))}
          </div>
        }
      />
      {q.isLoading ? <LoadingRows rows={8} /> : q.isError || !m ? <ErrorState error={q.error} retry={() => q.refetch()} /> : (
        <div className="space-y-6">
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            {["leads_discovered", "qualified_leads", "emails_sent", "emails_delivered", "reply_rate", "positive_reply_rate", "meetings_booked", "pipeline_value_cents"].map((k) =>
              m[k] ? <StatCard key={k} label={humanize(k.replace("_cents", ""))} value={fmtMetric(k, m[k])} metric={m[k]} /> : null,
            )}
          </div>
          {sim && (sim.emails_sent > 0 || sim.replies > 0 || sim.demo_leads > 0) && (
            <div className="flex flex-wrap items-center gap-2 rounded-lg border border-dashed p-3 text-xs text-muted-foreground">
              <SimulatedBadge label="Excluded" /> {sim.note} {sim.demo_leads} demo leads · {sim.emails_sent} dev-sink emails · {sim.replies} simulated replies.
            </div>
          )}
          <div className="grid gap-4 lg:grid-cols-2">
            <Card>
              <CardHeader><CardTitle>Emails sent per day</CardTitle><CardDescription><KindBadge kind="measured" /></CardDescription></CardHeader>
              <CardContent><BarSeries data={q.data!.timeseries} x="date" y="sent" valueLabel="emails sent" /></CardContent>
            </Card>
            <Card>
              <CardHeader><CardTitle>Replies per day</CardTitle><CardDescription><KindBadge kind="measured" /></CardDescription></CardHeader>
              <CardContent><BarSeries data={q.data!.timeseries} x="date" y="replies" valueLabel="replies" color="var(--chart-2)" /></CardContent>
            </Card>
          </div>

          <Card>
            <CardHeader>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <CardTitle className="flex items-center gap-2">Sales intelligence briefing <AiBadge label="AI assessment" /></CardTitle>
                  <CardDescription>A narrative over the measured metrics above. Interpretations are opinions, not facts.</CardDescription>
                </div>
                {can("member") && <Button variant="outline" onClick={brief} disabled={loadingInsights}><Sparkles /> {loadingInsights ? "Analysing…" : insights ? "Regenerate" : "Generate briefing"}</Button>}
              </div>
            </CardHeader>
            {insights && (
              <CardContent className="space-y-4">
                <div className="flex items-center gap-2">
                  <p className="font-medium">{insights.headline}</p>
                  {insights.simulated && <SimulatedBadge />}
                </div>
                <ul className="space-y-3">
                  {insights.insights.map((i, n) => (
                    <li key={n} className="rounded-lg border p-3 text-sm">
                      <p className="font-medium">{i.title}</p>
                      <p className="mt-1 text-muted-foreground">{i.detail}</p>
                      {i.metric_keys.length > 0 && <p className="mt-1.5 text-xs text-muted-foreground">Based on: {i.metric_keys.map(humanize).join(", ")}</p>}
                    </li>
                  ))}
                </ul>
                {insights.recommended_actions?.length > 0 && (
                  <div className="text-sm">
                    <p className="font-medium">Recommended actions</p>
                    <ul className="mt-1 list-disc pl-5 text-muted-foreground">{insights.recommended_actions.map((a) => <li key={a}>{a}</li>)}</ul>
                  </div>
                )}
              </CardContent>
            )}
          </Card>

          <Card className="pb-0">
            <CardHeader><CardTitle>Campaign performance</CardTitle><CardDescription>All-time, measured. Simulated sends shown separately.</CardDescription></CardHeader>
            {q.data!.campaigns.length ? (
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Campaign</TableHead><TableHead className="text-right">Sent</TableHead><TableHead className="text-right">Replies</TableHead>
                    <TableHead className="text-right">Reply rate</TableHead><TableHead className="text-right">Positive</TableHead>
                    <TableHead className="text-right">Bounce rate</TableHead><TableHead className="text-right">Simulated sends</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {q.data!.campaigns.map((c) => (
                    <TableRow key={c.id}>
                      <TableCell className="font-medium">{c.name}</TableCell>
                      <TableCell className="text-right tabular-nums">{c.sent}</TableCell>
                      <TableCell className="text-right tabular-nums">{c.replies}</TableCell>
                      <TableCell className="text-right tabular-nums">{fmtPercent(c.reply_rate)}</TableCell>
                      <TableCell className="text-right tabular-nums">{c.positive}</TableCell>
                      <TableCell className="text-right tabular-nums">{fmtPercent(c.bounce_rate)}</TableCell>
                      <TableCell className="text-right text-muted-foreground tabular-nums">{c.simulated_sent}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            ) : <CardContent className="pb-4 text-sm text-muted-foreground">No campaigns yet.</CardContent>}
          </Card>

          <Card>
            <CardHeader><CardTitle>All metrics</CardTitle><CardDescription>Every number with how it was produced.</CardDescription></CardHeader>
            <CardContent>
              <dl className="grid gap-x-8 gap-y-2 text-sm sm:grid-cols-2">
                {Object.entries(m).map(([k, v]) => (
                  <div key={k} className="flex items-center justify-between gap-3 border-b py-1.5">
                    <dt className="text-muted-foreground">{humanize(k.replace("_cents", "").replace("_usd", ""))}{v.note && <span className="block text-xs opacity-80">{v.note}</span>}</dt>
                    <dd className="flex items-center gap-2 text-right"><span className="font-medium tabular-nums">{fmtMetric(k, v)}</span><KindBadge kind={v.kind} note={v.note} /></dd>
                  </div>
                ))}
              </dl>
            </CardContent>
          </Card>
        </div>
      )}
    </>
  );
}
