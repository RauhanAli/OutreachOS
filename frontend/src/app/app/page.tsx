"use client";

import { useQuery } from "@tanstack/react-query";
import { ArrowRight, CalendarClock, CheckCircle2, Circle, Inbox, Mail, Target, Users } from "lucide-react";
import Link from "next/link";

import { BarSeries } from "@/components/app/charts";
import { ErrorState, PageHeader, SimulatedBadge, StatCard } from "@/components/app/common";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Progress } from "@/components/ui/progress";
import { Skeleton } from "@/components/ui/skeleton";
import { api } from "@/lib/api";
import { fmtNumber, fmtPercent } from "@/lib/format";
import { useSession } from "@/lib/session";
import type { AnalyticsOverview } from "@/lib/types";

interface Setup {
  steps: { key: string; label: string; done: boolean; href: string }[];
  replies_needing_review: number;
  tasks_due: number;
}

export default function OverviewPage() {
  const { session, workspaceId } = useSession();
  const setup = useQuery({ queryKey: ["setup", workspaceId], queryFn: () => api<Setup>("/analytics/setup") });
  const ov = useQuery({ queryKey: ["analytics", workspaceId, 30], queryFn: () => api<AnalyticsOverview>("/analytics/overview", { query: { days: 30 } }) });

  const steps = setup.data?.steps ?? [];
  const done = steps.filter((s) => s.done).length;
  const next = steps.find((s) => !s.done);
  const m = ov.data?.metrics;
  const sim = ov.data?.simulated_activity;
  const firstName = session.user.full_name.split(" ")[0];

  return (
    <>
      <PageHeader title={`Welcome back${firstName ? `, ${firstName}` : ""}`} description="Your outbound at a glance — last 30 days." />

      {setup.isError && <ErrorState error={setup.error} retry={() => setup.refetch()} />}

      {steps.length > 0 && done < steps.length && (
        <Card className="mb-6">
          <CardHeader>
            <CardTitle>Get set up</CardTitle>
            <CardDescription>
              {done} of {steps.length} steps complete. Each step unlocks the next — nothing is sent until you approve it.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <Progress value={(100 * done) / steps.length} />
            <ol className="grid gap-2 sm:grid-cols-2">
              {steps.map((s) => (
                <li key={s.key}>
                  <Link href={s.href} className="flex items-center gap-2.5 rounded-md px-2 py-1.5 text-sm hover:bg-muted">
                    {s.done ? <CheckCircle2 className="size-4 text-emerald-600" /> : <Circle className="size-4 text-muted-foreground" />}
                    <span className={s.done ? "text-muted-foreground line-through" : ""}>{s.label}</span>
                  </Link>
                </li>
              ))}
            </ol>
            {next && (
              <Button render={<Link href={next.href} />}>
                Next: {next.label} <ArrowRight className="size-4" />
              </Button>
            )}
          </CardContent>
        </Card>
      )}

      {(setup.data?.replies_needing_review || setup.data?.tasks_due) ? (
        <div className="mb-6 grid gap-3 sm:grid-cols-2">
          {!!setup.data?.replies_needing_review && (
            <Link href="/app/inbox?needs_review=1" className="flex items-center gap-3 rounded-xl border border-primary/30 bg-primary/5 p-4 hover:bg-primary/10">
              <Inbox className="size-5 text-primary" />
              <div className="flex-1 text-sm">
                <p className="font-medium">{setup.data.replies_needing_review} replies need your review</p>
                <p className="text-muted-foreground">Uncertain or sensitive replies are never answered automatically.</p>
              </div>
              <ArrowRight className="size-4" />
            </Link>
          )}
          {!!setup.data?.tasks_due && (
            <Link href="/app/pipeline?tab=tasks" className="flex items-center gap-3 rounded-xl border p-4 hover:bg-muted">
              <CalendarClock className="size-5 text-amber-600" />
              <div className="flex-1 text-sm">
                <p className="font-medium">{setup.data.tasks_due} tasks due</p>
                <p className="text-muted-foreground">Follow-ups and meetings waiting on you.</p>
              </div>
              <ArrowRight className="size-4" />
            </Link>
          )}
        </div>
      ) : null}

      {ov.isLoading ? (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {Array.from({ length: 4 }).map((_, i) => <Skeleton key={i} className="h-28" />)}
        </div>
      ) : ov.isError ? (
        <ErrorState error={ov.error} retry={() => ov.refetch()} />
      ) : m ? (
        <>
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <StatCard label="Leads discovered" value={fmtNumber(m.leads_discovered.value)} metric={m.leads_discovered} icon={Users} />
            <StatCard label="Qualified leads" value={fmtNumber(m.qualified_leads.value)} metric={m.qualified_leads} icon={Target} />
            <StatCard label="Emails sent" value={fmtNumber(m.emails_sent.value)} metric={m.emails_sent} icon={Mail} />
            <StatCard label="Reply rate" value={fmtPercent(m.reply_rate.value)} metric={m.reply_rate} icon={Inbox} />
          </div>
          {sim && (sim.emails_sent > 0 || sim.replies > 0 || sim.demo_leads > 0) && (
            <p className="mt-3 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
              <SimulatedBadge label="Excluded" /> Simulated activity not counted above: {sim.demo_leads} demo leads, {sim.emails_sent} dev-sink emails,{" "}
              {sim.replies} simulated replies.
            </p>
          )}
          <div className="mt-6 grid gap-4 lg:grid-cols-2">
            <Card>
              <CardHeader>
                <CardTitle>Emails sent per day</CardTitle>
                <CardDescription>Measured sends through your email provider.</CardDescription>
              </CardHeader>
              <CardContent>
                <BarSeries data={ov.data!.timeseries} x="date" y="sent" valueLabel="emails sent" />
              </CardContent>
            </Card>
            <Card>
              <CardHeader>
                <CardTitle>Replies per day</CardTitle>
                <CardDescription>Real inbound replies (simulated replies excluded).</CardDescription>
              </CardHeader>
              <CardContent>
                <BarSeries data={ov.data!.timeseries} x="date" y="replies" valueLabel="replies" color="var(--chart-2)" />
              </CardContent>
            </Card>
          </div>
          <div className="mt-4 grid gap-4 sm:grid-cols-3">
            <StatCard label="Positive replies" value={fmtNumber(m.positive_replies.value)} metric={m.positive_replies} />
            <StatCard label="Meetings booked" value={fmtNumber(m.meetings_booked.value)} metric={m.meetings_booked} />
            <StatCard label="Bounce rate" value={fmtPercent(m.bounce_rate.value)} metric={m.bounce_rate} />
          </div>
        </>
      ) : null}
    </>
  );
}
