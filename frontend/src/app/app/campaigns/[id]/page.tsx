"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Archive, ArrowLeft, CheckCheck, CheckCircle2, Circle, Pause, Play, Rocket, Sparkles, Users } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, use, useState } from "react";
import { toast } from "sonner";

import { CampaignSettingsFields, StepsEditor, type CampaignSettings } from "@/components/app/campaign-form";
import { DemoBadge, EmptyState, ErrorState, JobProgress, LoadingRows, ScorePill, StatCard, StatusBadge } from "@/components/app/common";
import { MessageCard } from "@/components/app/message-review";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader,
  AlertDialogTitle, AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { api, errorMessage } from "@/lib/api";
import { fmtDateTime, humanize } from "@/lib/format";
import { useJob } from "@/lib/hooks";
import { useSession } from "@/lib/session";
import type { Campaign, CampaignStep, EmailMessage, Enrollment, Job, Paged } from "@/lib/types";

const MESSAGE_FILTERS = [
  { key: "pending_approval", label: "Awaiting review" },
  { key: "approved", label: "Approved" },
  { key: "sent,delivered,bounced,complained,failed", label: "Sent" },
  { key: "rejected,cancelled", label: "Rejected" },
];

function LaunchDialog({ campaign, open, onOpenChange, onLaunched }: { campaign: Campaign; open: boolean; onOpenChange: (o: boolean) => void; onLaunched: () => void }) {
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const r = campaign.readiness;
  async function launch() {
    setBusy(true);
    try {
      await api(`/campaigns/${campaign.id}/launch`, { method: "POST", body: { confirm_compliance: confirm } });
      toast.success("Campaign launched — approved emails will send inside your send window");
      onOpenChange(false);
      onLaunched();
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Launch “{campaign.name}”</DialogTitle>
          <DialogDescription>
            {r?.approved_first_emails ?? 0} approved first email{r?.approved_first_emails === 1 ? "" : "s"} will start sending within your window
            ({campaign.send_window_start}:00–{campaign.send_window_end}:00 {campaign.timezone}), up to {campaign.daily_limit} per day. Follow-ups still need approval.
          </DialogDescription>
        </DialogHeader>
        {r?.transport === "dev_sink" && (
          <Alert>
            <AlertTitle>Development sink</AlertTitle>
            <AlertDescription>No email will actually leave the server. Sends are recorded as simulated.</AlertDescription>
          </Alert>
        )}
        <label className="flex items-start gap-2 rounded-lg border p-3 text-sm">
          <Checkbox checked={confirm} onCheckedChange={(v) => setConfirm(!!v)} className="mt-0.5" />
          <span>
            I confirm we have a lawful basis to email these contacts (for example legitimate interest for B2B outreach where permitted), that
            the content is accurate, and that we will honour every opt-out. Each email includes an unsubscribe link and our postal address.
          </span>
        </label>
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>Cancel</Button>
          <Button onClick={launch} disabled={!confirm || busy}><Rocket /> Launch campaign</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function Messages({ campaign, refresh }: { campaign: Campaign; refresh: () => void }) {
  const { workspaceId, workspace, can } = useSession();
  const [filter, setFilter] = useState(MESSAGE_FILTERS[0].key);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const q = useQuery({
    queryKey: ["campaign-messages", workspaceId, campaign.id, filter],
    queryFn: () => api<Paged<EmailMessage>>(`/campaigns/${campaign.id}/messages`, { query: { status: filter, page_size: 100 } }),
  });
  const reload = () => { q.refetch(); refresh(); };
  const pendingIds = q.data?.items.filter((m) => m.status === "pending_approval").map((m) => m.id) ?? [];

  async function bulkApprove(ids: string[]) {
    try {
      const r = await api<{ approved: number; errors: { error: string }[] }>(`/campaigns/${campaign.id}/messages/approve`, { method: "POST", body: { message_ids: ids } });
      toast.success(`Approved ${r.approved} email${r.approved === 1 ? "" : "s"}`, { description: r.errors.length ? `${r.errors.length} could not be approved: ${r.errors[0].error}` : undefined });
      setSelected(new Set());
      reload();
    } catch (e) {
      toast.error(errorMessage(e));
    }
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap gap-1">
          {MESSAGE_FILTERS.map((f) => (
            <Button key={f.key} size="sm" variant={filter === f.key ? "secondary" : "ghost"} onClick={() => { setFilter(f.key); setSelected(new Set()); }}>
              {f.label}
              {f.key === "pending_approval" && campaign.stats?.pending_approval ? <span className="ml-1 tabular-nums text-muted-foreground">{campaign.stats.pending_approval}</span> : null}
            </Button>
          ))}
        </div>
        {can("member") && filter === "pending_approval" && pendingIds.length > 0 && (
          <div className="flex gap-2">
            {selected.size > 0 && <Button size="sm" variant="outline" onClick={() => bulkApprove([...selected])}>Approve {selected.size} selected</Button>}
            <AlertDialog>
              <AlertDialogTrigger render={<Button size="sm" />}><CheckCheck /> Approve all {pendingIds.length}</AlertDialogTrigger>
              <AlertDialogContent>
                <AlertDialogHeader>
                  <AlertDialogTitle>Approve {pendingIds.length} emails?</AlertDialogTitle>
                  <AlertDialogDescription>Make sure you have read them, especially any with quality warnings. Approved emails are sent once the campaign is live.</AlertDialogDescription>
                </AlertDialogHeader>
                <AlertDialogFooter>
                  <AlertDialogCancel>Cancel</AlertDialogCancel>
                  <AlertDialogAction onClick={() => bulkApprove(pendingIds)}>Approve all</AlertDialogAction>
                </AlertDialogFooter>
              </AlertDialogContent>
            </AlertDialog>
          </div>
        )}
      </div>
      {q.isLoading ? <LoadingRows rows={4} /> : q.isError ? <ErrorState error={q.error} retry={() => q.refetch()} /> : !q.data?.items.length ? (
        <EmptyState title="No emails here" description={filter === "pending_approval" ? "Enroll contacts and generate drafts — they will appear here for review." : undefined} />
      ) : (
        <div className="space-y-3">
          {q.data.items.map((m) => (
            <MessageCard key={m.id} message={m} canEdit={can("member")} onChanged={reload}
              allowSimulate={workspace?.environment !== "production" && workspace?.environment !== "staging"}
              selected={selected.has(m.id)}
              onSelect={(v) => setSelected((s) => { const n = new Set(s); if (v) n.add(m.id); else n.delete(m.id); return n; })} />
          ))}
          {q.data.total > q.data.items.length && <p className="text-center text-xs text-muted-foreground">Showing {q.data.items.length} of {q.data.total}</p>}
        </div>
      )}
    </div>
  );
}

function Enrollments({ campaign }: { campaign: Campaign }) {
  const { workspaceId } = useSession();
  const q = useQuery({ queryKey: ["enrollments", workspaceId, campaign.id], queryFn: () => api<Enrollment[]>(`/campaigns/${campaign.id}/enrollments`) });
  if (q.isLoading) return <LoadingRows />;
  if (q.isError) return <ErrorState error={q.error} />;
  if (!q.data?.length)
    return <EmptyState icon={Users} title="No contacts enrolled" description="Select qualified contacts on the Contacts page and choose “Add to campaign”."
      action={<Button render={<Link href="/app/contacts?sort=score" />}>Choose contacts</Button>} />;
  return (
    <Card className="py-0">
      <Table>
        <TableHeader>
          <TableRow><TableHead>Contact</TableHead><TableHead>Score</TableHead><TableHead>Status</TableHead><TableHead>Step</TableHead><TableHead>Next send</TableHead></TableRow>
        </TableHeader>
        <TableBody>
          {q.data.map((e) => (
            <TableRow key={e.id}>
              <TableCell>
                <div className="flex items-center gap-1.5"><Link href={`/app/contacts/${e.contact.id}`} className="font-medium hover:underline">{e.contact.full_name}</Link>{e.contact.is_demo && <DemoBadge />}</div>
                <div className="text-xs text-muted-foreground">{e.contact.email}</div>
              </TableCell>
              <TableCell><ScorePill score={e.contact.latest_score} /></TableCell>
              <TableCell><StatusBadge status={e.status} />{e.error && <p className="mt-1 max-w-xs truncate text-xs text-destructive" title={e.error}>{e.error}</p>}</TableCell>
              <TableCell className="tabular-nums">{e.current_step || "—"}</TableCell>
              <TableCell className="text-xs text-muted-foreground">{fmtDateTime(e.next_send_at)}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </Card>
  );
}

function SequenceSettings({ campaign, refresh }: { campaign: Campaign; refresh: () => void }) {
  const { can } = useSession();
  const editable = can("member") && (campaign.status === "draft" || campaign.status === "paused");
  const [steps, setSteps] = useState<CampaignStep[]>(campaign.steps);
  const [settings, setSettings] = useState<CampaignSettings>(() => toSettings(campaign));
  const [busy, setBusy] = useState(false);

  async function save() {
    setBusy(true);
    try {
      const { timezone: _tz, ...rest } = settings;
      void _tz;
      await api(`/campaigns/${campaign.id}`, {
        method: "PATCH",
        body: { ...rest, sender_email: rest.sender_email || null, reply_to: rest.reply_to || null, steps: steps.map((s) => ({ delay_days: s.delay_days, angle: s.angle })) },
      });
      toast.success("Campaign saved");
      refresh();
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="grid gap-6 lg:grid-cols-2">
      <Card>
        <CardHeader>
          <CardTitle>Sequence</CardTitle>
          <CardDescription>{editable ? "Edit while the campaign is a draft or paused." : "Pause the campaign to edit steps."}</CardDescription>
        </CardHeader>
        <CardContent><StepsEditor steps={steps} onChange={setSteps} disabled={!editable} /></CardContent>
      </Card>
      <Card>
        <CardHeader><CardTitle>Sending settings</CardTitle><CardDescription>Timezone: {campaign.timezone}</CardDescription></CardHeader>
        <CardContent className="space-y-4">
          <CampaignSettingsFields value={settings} onChange={setSettings} showTimezone={false} disabled={!editable} />
          {editable && <Button onClick={save} disabled={busy}>Save changes</Button>}
        </CardContent>
      </Card>
    </div>
  );
}

function toSettings(c: Campaign): CampaignSettings {
  return {
    writing_style: c.writing_style, sender_name: c.sender_name ?? "", sender_email: c.sender_email ?? "", reply_to: c.reply_to ?? "",
    daily_limit: c.daily_limit, timezone: c.timezone, send_window_start: c.send_window_start, send_window_end: c.send_window_end,
    send_days: c.send_days, stop_on_reply: c.stop_on_reply,
  };
}

function CampaignInner({ id }: { id: string }) {
  const qc = useQueryClient();
  const router = useRouter();
  const params = useSearchParams();
  const { workspaceId, can } = useSession();
  const q = useQuery({ queryKey: ["campaign", id], queryFn: () => api<Campaign>(`/campaigns/${id}`) });
  const [jobId, setJobId] = useState<string | null>(null);
  const [planJobId, setPlanJobId] = useState<string | null>(params.get("plan_job"));
  const [launchOpen, setLaunchOpen] = useState(false);
  const refresh = () => {
    q.refetch();
    qc.invalidateQueries({ queryKey: ["campaign-messages", workspaceId, id] });
    qc.invalidateQueries({ queryKey: ["enrollments", workspaceId, id] });
    qc.invalidateQueries({ queryKey: ["campaigns", workspaceId] });
  };
  const draftJob = useJob(jobId, {
    onDone: (j) => {
      const r = j.result as { drafted?: number; failed?: number } | null;
      toast.success(`${r?.drafted ?? 0} drafts ready for review${r?.failed ? ` (${r.failed} failed)` : ""}`);
      refresh();
    },
    onError: (j) => toast.error(j.error ?? "Drafting failed"),
  });
  const planJob = useJob(planJobId, {
    onDone: () => { toast.success("AI planned the sequence angles"); refresh(); setPlanJobId(null); router.replace(`/app/campaigns/${id}`); },
    onError: (j) => toast.error(j.error ?? "Planning failed"),
  });

  async function action(path: string, msg: string) {
    try {
      await api(`/campaigns/${id}/${path}`, { method: "POST" });
      toast.success(msg);
      if (path === "archive") router.push("/app/campaigns");
      else refresh();
    } catch (e) {
      toast.error(errorMessage(e));
    }
  }
  async function draft() {
    try {
      const r = await api<{ job: Job }>(`/campaigns/${id}/draft`, { method: "POST" });
      setJobId(r.job.id);
    } catch (e) {
      toast.error(errorMessage(e));
    }
  }

  if (q.isLoading) return <LoadingRows rows={8} />;
  if (q.isError || !q.data) return <ErrorState error={q.error} retry={() => q.refetch()} />;
  const c = q.data;
  const s = c.stats;
  const r = c.readiness;
  const toDraft = (s?.enrollments.drafting ?? 0) + (s?.enrollments.failed ?? 0);
  const drafting = !!jobId && draftJob?.status !== "succeeded" && draftJob?.status !== "failed";
  const canLaunch = ["draft", "pending_approval", "paused"].includes(c.status);

  return (
    <>
      <Link href="/app/campaigns" className="mb-4 inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
        <ArrowLeft className="size-4" /> Campaigns
      </Link>
      <div className="mb-6 flex flex-col gap-3 lg:flex-row lg:items-start lg:justify-between">
        <div>
          <div className="flex items-center gap-2">
            <h1 className="text-2xl font-semibold tracking-tight">{c.name}</h1>
            <StatusBadge status={c.status} />
          </div>
          <p className="mt-1 text-sm text-muted-foreground">
            {humanize(c.writing_style)} · {c.steps.length} steps · up to {c.daily_limit}/day · {c.launched_at ? `launched ${fmtDateTime(c.launched_at)}` : "not launched"}
          </p>
        </div>
        {can("member") && (
          <div className="flex flex-wrap gap-2">
            {toDraft > 0 && <Button variant="outline" onClick={draft} disabled={drafting}><Sparkles /> Generate {toDraft} draft{toDraft === 1 ? "" : "s"}</Button>}
            {canLaunch && c.status !== "paused" && <Button onClick={() => setLaunchOpen(true)} disabled={!r?.ready}><Rocket /> Launch</Button>}
            {c.status === "active" && <Button variant="outline" onClick={() => action("pause", "Campaign paused")}><Pause /> Pause</Button>}
            {c.status === "paused" && can("admin") && <Button onClick={() => action("resume", "Campaign resumed")}><Play /> Resume</Button>}
            {can("admin") && (
              <AlertDialog>
                <AlertDialogTrigger render={<Button variant="ghost" />}><Archive /> Archive</AlertDialogTrigger>
                <AlertDialogContent>
                  <AlertDialogHeader>
                    <AlertDialogTitle>Archive this campaign?</AlertDialogTitle>
                    <AlertDialogDescription>All active sequences stop immediately. Sent emails and replies are kept.</AlertDialogDescription>
                  </AlertDialogHeader>
                  <AlertDialogFooter>
                    <AlertDialogCancel>Cancel</AlertDialogCancel>
                    <AlertDialogAction variant="destructive" onClick={() => action("archive", "Campaign archived")}>Archive</AlertDialogAction>
                  </AlertDialogFooter>
                </AlertDialogContent>
              </AlertDialog>
            )}
          </div>
        )}
      </div>

      <div className="space-y-3">
        {planJobId && <JobProgress job={planJob} label="AI is planning sequence angles" />}
        {jobId && <JobProgress job={draftJob} label="Writing personalised drafts" />}
      </div>

      <div className="mt-4 mb-6 grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
        <StatCard label="Enrolled" value={Object.values(s?.enrollments ?? {}).reduce((a, b) => a + b, 0)} />
        <StatCard label="Awaiting review" value={s?.pending_approval ?? 0} />
        <StatCard label="Approved" value={s?.approved ?? 0} />
        <StatCard label="Sent" value={s?.sent ?? 0} />
        <StatCard label="Replies" value={s?.replies ?? 0} />
      </div>

      {canLaunch && r && (
        <Card size="sm" className="mb-6">
          <CardHeader>
            <CardTitle>Launch checklist</CardTitle>
            <CardDescription>
              {r.requires_first_campaign_approval ? "This is your workspace's first campaign: a person must approve emails before anything is sent." : "All items must be complete before launch."}
            </CardDescription>
          </CardHeader>
          <CardContent>
            {r.ready ? (
              <p className="flex items-center gap-2 text-sm"><CheckCircle2 className="size-4 text-emerald-600" /> Ready to launch: {r.approved_first_emails} approved first email{r.approved_first_emails === 1 ? "" : "s"}.</p>
            ) : (
              <>
                <ul className="grid gap-1.5 text-sm sm:grid-cols-2">
                  {r.gaps.map((g) => (
                    <li key={g} className="flex items-center gap-2"><Circle className="size-4 shrink-0 text-muted-foreground" />{g}</li>
                  ))}
                </ul>
                <p className="mt-3 text-xs text-muted-foreground">
                  Sender name, sender email and postal address are set in <Link className="underline" href="/app/settings">Settings</Link>. Approve first emails in the Emails tab below.
                </p>
              </>
            )}
          </CardContent>
        </Card>
      )}

      <Tabs defaultValue="review">
        <TabsList className="mb-4">
          <TabsTrigger value="review">Emails</TabsTrigger>
          <TabsTrigger value="contacts">Contacts</TabsTrigger>
          <TabsTrigger value="settings">Sequence & settings</TabsTrigger>
        </TabsList>
        <TabsContent value="review"><Messages campaign={c} refresh={refresh} /></TabsContent>
        <TabsContent value="contacts"><Enrollments campaign={c} /></TabsContent>
        <TabsContent value="settings"><SequenceSettings key={JSON.stringify([c.status, c.steps, toSettings(c)])} campaign={c} refresh={refresh} /></TabsContent>
      </Tabs>
      <LaunchDialog campaign={c} open={launchOpen} onOpenChange={setLaunchOpen} onLaunched={refresh} />
    </>
  );
}

export default function CampaignPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  return (
    <Suspense>
      <CampaignInner id={id} />
    </Suspense>
  );
}
