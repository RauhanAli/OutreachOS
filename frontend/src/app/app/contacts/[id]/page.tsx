"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowDownLeft, ArrowLeft, ArrowUpRight, Building2, CheckSquare, FileSearch, KanbanSquare, ExternalLink, Mail, MapPin, Square, Trash2 } from "lucide-react";
import Link from "next/link";
import { use, useState } from "react";
import { toast } from "sonner";

import { ResearchDialog } from "@/components/app/bulk-actions";
import {
  DemoBadge, EmailStatusBadge, EmptyState, ErrorState, LoadingRows, NativeSelect, ScorePill, SimulatedBadge, StatusBadge,
} from "@/components/app/common";
import { ResearchView } from "@/components/app/research/research-view";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter,
  AlertDialogHeader, AlertDialogTitle, AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { api, errorMessage } from "@/lib/api";
import { BASIS_LABEL, LEAD_STATUSES } from "@/lib/constants";
import { fmtDate, fmtDateTime, humanize, timeAgo } from "@/lib/format";
import { useSession } from "@/lib/session";
import type { ContactDetail, LeadScore } from "@/lib/types";
import { cn } from "@/lib/utils";

function ScoreBreakdown({ score }: { score: LeadScore }) {
  return (
    <div className="space-y-4">
      <div className="flex items-center gap-4">
        <div className="text-4xl font-semibold tabular-nums">{score.score}</div>
        <div>
          <StatusBadge status={score.status} />
          <p className="mt-1 text-xs text-muted-foreground">Scored {timeAgo(score.created_at)} · {score.scoring_version}</p>
        </div>
      </div>
      <p className="text-sm">{score.reasoning}</p>
      <ul className="space-y-2.5">
        {score.breakdown.map((b) => {
          const basis = BASIS_LABEL[b.basis] ?? BASIS_LABEL.missing;
          return (
            <li key={b.criterion}>
              <div className="flex items-center justify-between gap-2 text-sm">
                <span className="font-medium">{b.label}</span>
                <span className="tabular-nums text-muted-foreground">{b.points}/{b.max}</span>
              </div>
              <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-muted">
                <div className="h-full rounded-full bg-primary" style={{ width: `${b.max ? (100 * b.points) / b.max : 0}%` }} />
              </div>
              <div className="mt-1 flex flex-wrap items-center gap-2 text-xs">
                <Tooltip>
                  <TooltipTrigger render={<span className={cn("font-medium", basis.cls)} />}>{basis.label}</TooltipTrigger>
                  <TooltipContent>{basis.tip}</TooltipContent>
                </Tooltip>
                <span className="text-muted-foreground">{b.detail}</span>
              </div>
            </li>
          );
        })}
      </ul>
      {score.missing_information?.length > 0 && (
        <div className="rounded-md bg-muted/50 p-3 text-xs">
          <p className="font-medium">Missing information</p>
          <ul className="mt-1 list-disc pl-4 text-muted-foreground">{score.missing_information.map((m) => <li key={m}>{m}</li>)}</ul>
        </div>
      )}
    </div>
  );
}

export default function ContactPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const qc = useQueryClient();
  const { workspaceId, can } = useSession();
  const q = useQuery({ queryKey: ["contact", workspaceId, id], queryFn: () => api<ContactDetail>(`/contacts/${id}`) });
  const [note, setNote] = useState("");
  const [task, setTask] = useState({ title: "", due_at: "" });
  const [research, setResearch] = useState(false);
  const refresh = () => qc.invalidateQueries({ queryKey: ["contact", workspaceId, id] });

  async function call(path: string, body: unknown, msg: string, method = "POST") {
    try {
      await api(path, { method, body });
      refresh();
      toast.success(msg);
      return true;
    } catch (e) {
      toast.error(errorMessage(e));
      return false;
    }
  }

  if (q.isLoading) return <LoadingRows rows={8} />;
  if (q.isError || !q.data) return <ErrorState error={q.error} retry={() => q.refetch()} />;
  const c = q.data;
  const latest = c.scores[0];

  return (
    <>
      <Link href="/app/contacts" className="mb-4 inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
        <ArrowLeft className="size-4" /> Contacts
      </Link>
      <div className="mb-6 flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-2xl font-semibold tracking-tight">{c.full_name}</h1>
            {c.is_demo && <DemoBadge />}
            <StatusBadge status={c.status} />
          </div>
          <p className="mt-1 text-muted-foreground">{c.title ?? "No title"}{c.company && <> · <Link className="hover:underline" href={`/app/companies/${c.company.id}`}>{c.company.name}</Link></>}</p>
          <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-2 text-sm">
            <span className="flex items-center gap-1.5"><Mail className="size-4 text-muted-foreground" />{c.email ?? "No email"} <EmailStatusBadge status={c.email_status} /></span>
            {(c.city || c.country) && <span className="flex items-center gap-1.5"><MapPin className="size-4 text-muted-foreground" />{[c.city, c.country].filter(Boolean).join(", ")}</span>}
            {c.linkedin_url && <a href={c.linkedin_url} target="_blank" rel="noreferrer noopener" className="flex items-center gap-1.5 hover:underline"><ExternalLink className="size-4 text-muted-foreground" />LinkedIn</a>}
          </div>
          <p className="mt-2 text-xs text-muted-foreground">
            Source: {c.source_provider ?? "unknown"}{c.source_fetched_at && <> · fetched {fmtDate(c.source_fetched_at)}</>}
          </p>
        </div>
        {can("member") && (
          <div className="flex flex-wrap items-center gap-2">
            <NativeSelect className="w-40" value={c.status} aria-label="Lead status" disabled={c.status === "unsubscribed"}
              onChange={(e) => call(`/contacts/${c.id}`, { status: e.target.value }, "Status updated", "PATCH")}>
              {LEAD_STATUSES.map((s) => <option key={s} value={s}>{humanize(s)}</option>)}
            </NativeSelect>
            <Button variant="outline" onClick={() => setResearch(true)}><FileSearch /> Research & qualify</Button>
            {!c.opportunities.length && (
              <Button variant="outline" onClick={() => call("/opportunities", { contact_id: c.id }, "Opportunity created")}>
                <KanbanSquare /> Create opportunity
              </Button>
            )}
            {can("admin") && (
              <AlertDialog>
                <AlertDialogTrigger render={<Button variant="ghost" size="icon" aria-label="Erase contact" />}><Trash2 /></AlertDialogTrigger>
                <AlertDialogContent>
                  <AlertDialogHeader>
                    <AlertDialogTitle>Erase {c.full_name}?</AlertDialogTitle>
                    <AlertDialogDescription>
                      Permanently deletes this person&apos;s data, messages and notes (e.g. for a GDPR erasure request). Their address stays on the
                      suppression list so they are never contacted again. This cannot be undone.
                    </AlertDialogDescription>
                  </AlertDialogHeader>
                  <AlertDialogFooter>
                    <AlertDialogCancel>Cancel</AlertDialogCancel>
                    <AlertDialogAction variant="destructive" onClick={async () => {
                      try { await api(`/contacts/${c.id}`, { method: "DELETE" }); toast.success("Contact erased"); window.location.href = "/app/contacts"; }
                      catch (e) { toast.error(errorMessage(e)); }
                    }}>Erase</AlertDialogAction>
                  </AlertDialogFooter>
                </AlertDialogContent>
              </AlertDialog>
            )}
          </div>
        )}
      </div>

      <div className="grid gap-6 lg:grid-cols-[1fr_340px]">
        <Tabs defaultValue="activity">
          <TabsList className="mb-4">
            <TabsTrigger value="activity">Activity</TabsTrigger>
            <TabsTrigger value="research">Research</TabsTrigger>
            <TabsTrigger value="notes">Notes & tasks</TabsTrigger>
          </TabsList>
          <TabsContent value="activity">
            {!c.timeline.length ? (
              <EmptyState icon={Mail} title="No emails yet" description="Add this contact to a campaign to start a conversation." />
            ) : (
              <ol className="space-y-3">
                {c.timeline.map((t) => (
                  <li key={t.type + t.id} className={cn("rounded-xl border p-4", t.type === "email_in" && "border-primary/30 bg-primary/5")}>
                    <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                      {t.type === "email_out" ? <ArrowUpRight className="size-3.5" /> : <ArrowDownLeft className="size-3.5 text-primary" />}
                      <span className="font-medium text-foreground">{t.type === "email_out" ? `${["sent", "delivered", "bounced", "complained"].includes(t.status ?? "") ? "Sent" : "Draft"}${t.step ? ` · step ${t.step}` : ""}` : "Reply"}</span>
                      {t.status && <StatusBadge status={t.status} />}
                      {t.category && <StatusBadge status={t.category} />}
                      {t.simulated && <SimulatedBadge />}
                      <span>{fmtDateTime(t.at)}</span>
                    </div>
                    <p className="mt-2 text-sm font-medium">{t.subject}</p>
                    <p className="mt-1 line-clamp-6 text-sm whitespace-pre-wrap text-muted-foreground">{t.body}</p>
                  </li>
                ))}
              </ol>
            )}
          </TabsContent>
          <TabsContent value="research">
            {c.research ? <Card><CardContent><ResearchView research={c.research} /></CardContent></Card> : (
              <EmptyState icon={FileSearch} title="Not researched yet" description="Run research to gather evidence about this contact's company."
                action={can("member") && <Button onClick={() => setResearch(true)}>Research & qualify</Button>} />
            )}
          </TabsContent>
          <TabsContent value="notes" className="space-y-6">
            {can("member") && (
              <div className="space-y-2">
                <Textarea rows={3} placeholder="Add a note…" value={note} onChange={(e) => setNote(e.target.value)} />
                <Button size="sm" disabled={!note.trim()} onClick={async () => { if (await call("/notes", { body: note, contact_id: c.id }, "Note added")) setNote(""); }}>Add note</Button>
              </div>
            )}
            <ul className="space-y-2">
              {c.notes.map((n) => (
                <li key={n.id} className="rounded-lg border p-3 text-sm">
                  <p className="whitespace-pre-wrap">{n.body}</p>
                  <p className="mt-1 text-xs text-muted-foreground">{fmtDateTime(n.created_at)}</p>
                </li>
              ))}
            </ul>
            <div>
              <h3 className="mb-2 text-sm font-semibold">Tasks</h3>
              {can("member") && (
                <div className="mb-3 flex flex-col gap-2 sm:flex-row">
                  <Input placeholder="Follow up about pricing" value={task.title} onChange={(e) => setTask({ ...task, title: e.target.value })} />
                  <Input type="date" className="sm:w-44" value={task.due_at} onChange={(e) => setTask({ ...task, due_at: e.target.value })} />
                  <Button disabled={!task.title.trim()} onClick={async () => {
                    if (await call("/tasks", { title: task.title, kind: "follow_up", contact_id: c.id, due_at: task.due_at ? new Date(task.due_at + "T09:00:00").toISOString() : null }, "Task added"))
                      setTask({ title: "", due_at: "" });
                  }}>Add</Button>
                </div>
              )}
              <ul className="space-y-1">
                {c.tasks.map((t) => (
                  <li key={t.id}>
                    <button className="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-sm hover:bg-muted" disabled={!can("member")}
                      onClick={() => call(`/tasks/${t.id}/toggle`, {}, t.completed_at ? "Task reopened" : "Task completed")}>
                      {t.completed_at ? <CheckSquare className="size-4 text-emerald-600" /> : <Square className="size-4 text-muted-foreground" />}
                      <span className={cn("flex-1", t.completed_at && "text-muted-foreground line-through")}>{t.title}</span>
                      <span className="text-xs text-muted-foreground">{t.due_at ? fmtDate(t.due_at) : ""}</span>
                    </button>
                  </li>
                ))}
                {!c.tasks.length && <li className="text-sm text-muted-foreground">No tasks.</li>}
              </ul>
            </div>
          </TabsContent>
        </Tabs>

        <div className="space-y-4">
          <Card>
            <CardHeader>
              <CardTitle>Lead score</CardTitle>
              <CardDescription>Deterministic and weighted. Each criterion shows what it is based on.</CardDescription>
            </CardHeader>
            <CardContent>{latest ? <ScoreBreakdown score={latest} /> : <ScorePill score={null} />}</CardContent>
          </Card>
          {c.opportunities.length > 0 && (
            <Card size="sm">
              <CardHeader><CardTitle>Opportunities</CardTitle></CardHeader>
              <CardContent className="space-y-1.5">
                {c.opportunities.map((o) => (
                  <Link key={o.id} href="/app/pipeline" className="flex items-center justify-between gap-2 text-sm hover:underline">
                    <span className="truncate">{o.title}</span><StatusBadge status={o.stage} />
                  </Link>
                ))}
              </CardContent>
            </Card>
          )}
          {c.company && (
            <Card size="sm">
              <CardHeader><CardTitle className="flex items-center gap-2"><Building2 className="size-4" />{c.company.name}</CardTitle></CardHeader>
              <CardContent className="space-y-1 text-sm text-muted-foreground">
                <p>{c.company.industry ?? "Industry unknown"}</p>
                <p>{c.company.employee_count ? `${c.company.employee_count} employees` : "Size unknown"}</p>
                {c.company.domain && <p>{c.company.domain}</p>}
              </CardContent>
            </Card>
          )}
        </div>
      </div>
      {research && <ResearchDialog open onOpenChange={(o) => { setResearch(o); if (!o) refresh(); }} contactIds={[c.id]} />}
    </>
  );
}
