"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { CalendarClock, CheckSquare, KanbanSquare, Square } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { toast } from "sonner";

import { DemoBadge, EmptyState, ErrorState, Field, LoadingRows, NativeSelect, PageHeader } from "@/components/app/common";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import { api, errorMessage } from "@/lib/api";
import { fmtDate, fmtDateTime, fmtMoney, humanize } from "@/lib/format";
import { useSession } from "@/lib/session";
import type { Opportunity, TaskItem } from "@/lib/types";
import { cn } from "@/lib/utils";

const STAGE_TONE: Record<string, string> = {
  new: "bg-zinc-400", qualified: "bg-sky-500", meeting_scheduled: "bg-primary", proposal: "bg-amber-500", won: "bg-emerald-500", lost: "bg-red-500",
};

function toLocalInput(v: string | null) {
  if (!v) return "";
  const d = new Date(v);
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}

function OppDialog({ opp, stages, onClose, onSaved }: { opp: Opportunity; stages: string[]; onClose: () => void; onSaved: () => void }) {
  const [f, setF] = useState({
    title: opp.title, stage: opp.stage, value: opp.value_cents ? String(opp.value_cents / 100) : "", meeting_at: toLocalInput(opp.meeting_at),
    meeting_status: opp.meeting_status ?? "", meeting_link: opp.meeting_link ?? "", lost_reason: opp.lost_reason ?? "",
  });
  const [busy, setBusy] = useState(false);
  async function save() {
    setBusy(true);
    try {
      await api(`/opportunities/${opp.id}`, {
        method: "PATCH",
        body: {
          title: f.title, stage: f.stage, value_cents: f.value ? Math.round(Number(f.value) * 100) : null,
          meeting_at: f.meeting_at ? new Date(f.meeting_at).toISOString() : null, meeting_status: f.meeting_status || null,
          meeting_link: f.meeting_link || null, lost_reason: f.stage === "lost" ? f.lost_reason || null : null,
        },
      });
      toast.success("Opportunity updated");
      onSaved();
      onClose();
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader><DialogTitle>Edit opportunity</DialogTitle></DialogHeader>
        <div className="grid gap-3 sm:grid-cols-2">
          <div className="sm:col-span-2"><Field label="Title"><Input value={f.title} onChange={(e) => setF({ ...f, title: e.target.value })} /></Field></div>
          <Field label="Stage">
            <NativeSelect value={f.stage} onChange={(e) => setF({ ...f, stage: e.target.value })}>
              {stages.map((s) => <option key={s} value={s}>{humanize(s)}</option>)}
            </NativeSelect>
          </Field>
          <Field label="Value (USD)"><Input type="number" min={0} value={f.value} onChange={(e) => setF({ ...f, value: e.target.value })} /></Field>
          <Field label="Meeting time"><Input type="datetime-local" value={f.meeting_at} onChange={(e) => setF({ ...f, meeting_at: e.target.value })} /></Field>
          <Field label="Meeting status">
            <NativeSelect value={f.meeting_status} onChange={(e) => setF({ ...f, meeting_status: e.target.value })}>
              <option value="">—</option>
              {["requested", "scheduled", "held", "no_show", "cancelled"].map((s) => <option key={s} value={s}>{humanize(s)}</option>)}
            </NativeSelect>
          </Field>
          <div className="sm:col-span-2"><Field label="Meeting link"><Input value={f.meeting_link} onChange={(e) => setF({ ...f, meeting_link: e.target.value })} placeholder="https://" /></Field></div>
          {f.stage === "lost" && (
            <div className="sm:col-span-2"><Field label="Lost reason"><Textarea rows={2} value={f.lost_reason} onChange={(e) => setF({ ...f, lost_reason: e.target.value })} /></Field></div>
          )}
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={onClose}>Cancel</Button>
          <Button onClick={save} disabled={busy}>Save</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function Board() {
  const { workspaceId, can } = useSession();
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["opportunities", workspaceId], queryFn: () => api<{ stages: string[]; items: Opportunity[] }>("/opportunities") });
  const [editing, setEditing] = useState<Opportunity | null>(null);
  const refresh = () => qc.invalidateQueries({ queryKey: ["opportunities", workspaceId] });

  async function move(o: Opportunity, stage: string) {
    try {
      await api(`/opportunities/${o.id}`, { method: "PATCH", body: { stage } });
      refresh();
    } catch (e) {
      toast.error(errorMessage(e));
    }
  }

  if (q.isLoading) return <LoadingRows rows={6} />;
  if (q.isError || !q.data) return <ErrorState error={q.error} retry={() => q.refetch()} />;
  const { stages, items } = q.data;
  if (!items.length)
    return <EmptyState icon={KanbanSquare} title="No opportunities yet"
      description="Interested and meeting-request replies create opportunities automatically. You can also create one from any contact." />;

  return (
    <>
      <div className="flex gap-3 overflow-x-auto pb-4">
        {stages.map((stage) => {
          const col = items.filter((o) => o.stage === stage);
          const total = col.reduce((a, o) => a + (o.value_cents ?? 0), 0);
          return (
            <div key={stage} className="flex w-72 shrink-0 flex-col rounded-xl border bg-muted/30">
              <div className="flex items-center justify-between gap-2 px-3 py-2.5">
                <div className="flex items-center gap-2 text-sm font-medium">
                  <span className={cn("size-2 rounded-full", STAGE_TONE[stage])} />
                  {humanize(stage)} <span className="text-muted-foreground tabular-nums">{col.length}</span>
                </div>
                {total > 0 && <span className="text-xs text-muted-foreground tabular-nums">{fmtMoney(total)}</span>}
              </div>
              <div className="flex-1 space-y-2 px-2 pb-2">
                {col.map((o) => (
                  <Card key={o.id} size="sm" className="cursor-pointer transition-shadow hover:shadow-md" onClick={() => can("member") && setEditing(o)}>
                    <CardContent className="space-y-2">
                      <p className="text-sm leading-snug font-medium">{o.title}</p>
                      {o.meeting_status === "requested" && (
                        <p className="flex items-center gap-1 text-xs font-medium text-amber-700 dark:text-amber-400">
                          <CalendarClock className="size-3" /> Meeting requested — not booked yet
                        </p>
                      )}
                      {o.contact && (
                        <div className="flex items-center gap-1.5 text-xs text-muted-foreground">
                          <Link href={`/app/contacts/${o.contact.id}`} onClick={(e) => e.stopPropagation()} className="hover:underline">{o.contact.full_name}</Link>
                          {o.company && <>· {o.company.name}</>}
                          {o.contact.is_demo && <DemoBadge />}
                        </div>
                      )}
                      <div className="flex items-center justify-between text-xs">
                        <span className="font-medium tabular-nums">{o.value_cents ? fmtMoney(o.value_cents, o.currency) : <span className="text-muted-foreground">No value</span>}</span>
                        {o.meeting_at && <span className="flex items-center gap-1 text-muted-foreground"><CalendarClock className="size-3" />{fmtDate(o.meeting_at, { month: "short", day: "numeric" })}</span>}
                      </div>
                      {can("member") && (
                        <NativeSelect className="h-7 text-xs" value={o.stage} onClick={(e) => e.stopPropagation()} onChange={(e) => move(o, e.target.value)} aria-label="Move to stage">
                          {stages.map((s) => <option key={s} value={s}>Move to: {humanize(s)}</option>)}
                        </NativeSelect>
                      )}
                    </CardContent>
                  </Card>
                ))}
              </div>
            </div>
          );
        })}
      </div>
      {editing && <OppDialog opp={editing} stages={stages} onClose={() => setEditing(null)} onSaved={refresh} />}
    </>
  );
}

function Tasks() {
  const { workspaceId, can } = useSession();
  const [showDone, setShowDone] = useState(false);
  const [title, setTitle] = useState("");
  const [due, setDue] = useState("");
  const q = useQuery({ queryKey: ["tasks", workspaceId, showDone], queryFn: () => api<TaskItem[]>("/tasks", { query: { include_done: showDone } }) });

  async function add() {
    try {
      await api("/tasks", { method: "POST", body: { title, kind: "todo", due_at: due ? new Date(due + "T09:00:00").toISOString() : null } });
      setTitle("");
      setDue("");
      q.refetch();
    } catch (e) {
      toast.error(errorMessage(e));
    }
  }
  async function toggle(t: TaskItem) {
    try {
      await api(`/tasks/${t.id}/toggle`, { method: "POST" });
      q.refetch();
    } catch (e) {
      toast.error(errorMessage(e));
    }
  }
  const [now] = useState(() => Date.now());
  return (
    <div className="max-w-3xl space-y-4">
      {can("member") && (
        <div className="flex flex-col gap-2 sm:flex-row">
          <Input placeholder="New task" value={title} onChange={(e) => setTitle(e.target.value)} onKeyDown={(e) => e.key === "Enter" && title.trim() && add()} />
          <Input type="date" className="sm:w-44" value={due} onChange={(e) => setDue(e.target.value)} />
          <Button onClick={add} disabled={!title.trim()}>Add task</Button>
        </div>
      )}
      <label className="flex items-center gap-2 text-sm text-muted-foreground">
        <input type="checkbox" checked={showDone} onChange={(e) => setShowDone(e.target.checked)} /> Show completed
      </label>
      {q.isLoading ? <LoadingRows /> : !q.data?.length ? <EmptyState title="No tasks" description="Follow-up tasks are created automatically from replies like “get back to me next quarter”." /> : (
        <Card className="py-1">
          <ul className="divide-y">
            {q.data.map((t) => {
              const overdue = !t.completed_at && t.due_at && new Date(t.due_at).getTime() < now;
              return (
                <li key={t.id} className="flex items-center gap-3 px-4 py-2.5">
                  <button onClick={() => toggle(t)} disabled={!can("member")} aria-label={t.completed_at ? "Reopen task" : "Complete task"}>
                    {t.completed_at ? <CheckSquare className="size-4 text-emerald-600" /> : <Square className="size-4 text-muted-foreground" />}
                  </button>
                  <div className="min-w-0 flex-1">
                    <p className={cn("text-sm", t.completed_at && "text-muted-foreground line-through")}>{t.title}</p>
                    <p className="text-xs text-muted-foreground">
                      {humanize(t.kind)}
                      {t.contact_id && <> · <Link className="hover:underline" href={`/app/contacts/${t.contact_id}`}>{t.contact_name}</Link></>}
                    </p>
                  </div>
                  <span className={cn("text-xs", overdue ? "font-medium text-destructive" : "text-muted-foreground")}>{t.due_at ? fmtDateTime(t.due_at) : "No due date"}</span>
                </li>
              );
            })}
          </ul>
        </Card>
      )}
    </div>
  );
}

function PipelineInner() {
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  return (
    <>
      <PageHeader title="Sales Pipeline" description="Opportunities from positive replies, plus the tasks that keep them moving." />
      <Tabs value={params.get("tab") ?? "board"} onValueChange={(v) => router.replace(`${pathname}?tab=${v}`)}>
        <TabsList className="mb-4">
          <TabsTrigger value="board">Board</TabsTrigger>
          <TabsTrigger value="tasks">Tasks</TabsTrigger>
        </TabsList>
        <TabsContent value="board"><Board /></TabsContent>
        <TabsContent value="tasks"><Tasks /></TabsContent>
      </Tabs>
    </>
  );
}

export default function PipelinePage() {
  return (
    <Suspense>
      <PipelineInner />
    </Suspense>
  );
}
