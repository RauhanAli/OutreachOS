"use client";

import { useQuery } from "@tanstack/react-query";
import { Megaphone, Plus, Sparkles } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { toast } from "sonner";

import { CampaignSettingsFields, StepsEditor, type CampaignSettings } from "@/components/app/campaign-form";
import { EmptyState, ErrorState, Field, LoadingRows, NativeSelect, PageHeader, StatusBadge } from "@/components/app/common";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { api, errorMessage } from "@/lib/api";
import { fmtDate, humanize } from "@/lib/format";
import { useSession } from "@/lib/session";
import type { Campaign, CampaignStep, ICP } from "@/lib/types";

function NewCampaignDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (o: boolean) => void }) {
  const router = useRouter();
  const { workspaceId, workspace } = useSession();
  const icps = useQuery({ queryKey: ["icps", workspaceId], queryFn: () => api<ICP[]>("/icps"), enabled: open });
  const ws = workspace?.settings ?? {};
  const [name, setName] = useState("");
  const [icpId, setIcpId] = useState("");
  const [settings, setSettings] = useState<CampaignSettings>({
    writing_style: "consultative", sender_name: ws.sender_name ?? "", sender_email: ws.sender_email ?? "", reply_to: ws.reply_to ?? "",
    daily_limit: 30, timezone: ws.timezone ?? Intl.DateTimeFormat().resolvedOptions().timeZone ?? "UTC",
    send_window_start: 9, send_window_end: 17, send_days: [0, 1, 2, 3, 4], stop_on_reply: true,
  });
  const [aiPlan, setAiPlan] = useState(true);
  const [steps, setSteps] = useState<CampaignStep[]>([{ step_number: 1, delay_days: 0, angle: "" }, { step_number: 2, delay_days: 3, angle: "" }, { step_number: 3, delay_days: 5, angle: "" }]);
  const [busy, setBusy] = useState(false);

  async function create() {
    setBusy(true);
    try {
      const body = {
        name, icp_id: icpId || null, ...settings,
        sender_email: settings.sender_email || null, reply_to: settings.reply_to || null,
        steps: steps.map((s) => ({ delay_days: s.delay_days, angle: s.angle })),
        ai_plan_steps: aiPlan ? steps.length : null,
      };
      const c = await api<Campaign & { job: { id: string } | null }>("/campaigns", { method: "POST", body });
      toast.success("Campaign created");
      router.push(`/app/campaigns/${c.id}${c.job ? `?plan_job=${c.job.id}` : ""}`);
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>New campaign</DialogTitle>
          <DialogDescription>Campaigns start as drafts. Nothing is sent until you approve emails and launch.</DialogDescription>
        </DialogHeader>
        <div className="space-y-5">
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Campaign name"><Input value={name} onChange={(e) => setName(e.target.value)} placeholder="Q1 · Logistics ops leaders" /></Field>
            <Field label="ICP">
              <NativeSelect value={icpId} onChange={(e) => setIcpId(e.target.value)}>
                <option value="">No ICP</option>
                {icps.data?.filter((i) => i.status === "approved").map((i) => <option key={i.id} value={i.id}>{i.name}</option>)}
              </NativeSelect>
            </Field>
          </div>
          <CampaignSettingsFields value={settings} onChange={setSettings} />
          <div className="space-y-3 rounded-lg border p-4">
            <div className="flex items-center justify-between gap-2">
              <div>
                <p className="text-sm font-medium">Sequence</p>
                <p className="text-xs text-muted-foreground">Initial email plus follow-ups. Each step is personalised per contact.</p>
              </div>
              <label className="flex items-center gap-2 text-sm"><Switch checked={aiPlan} onCheckedChange={setAiPlan} /> <Sparkles className="size-3.5" /> AI plans angles</label>
            </div>
            <StepsEditor steps={steps} onChange={setSteps} />
          </div>
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>Cancel</Button>
          <Button onClick={create} disabled={busy || !name.trim() || !settings.send_days.length}>Create campaign</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

export default function CampaignsPage() {
  const { workspaceId, can } = useSession();
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const q = useQuery({ queryKey: ["campaigns", workspaceId], queryFn: () => api<Campaign[]>("/campaigns") });

  return (
    <>
      <PageHeader
        title="Campaigns"
        description="Personalised multi-step sequences. Every email is reviewed before your first launch, and sending respects windows, limits and opt-outs."
        actions={can("member") && <Button onClick={() => setOpen(true)}><Plus /> New campaign</Button>}
      />
      {q.isLoading ? <LoadingRows /> : q.isError ? <ErrorState error={q.error} retry={() => q.refetch()} /> : !q.data?.length ? (
        <EmptyState icon={Megaphone} title="No campaigns yet" description="Create a campaign, enroll qualified contacts, and review AI-drafted emails."
          action={can("member") && <Button onClick={() => setOpen(true)}><Plus /> New campaign</Button>} />
      ) : (
        <Card className="py-0">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Campaign</TableHead><TableHead>Status</TableHead><TableHead className="text-right">Contacts</TableHead>
                <TableHead className="text-right">Awaiting review</TableHead><TableHead className="text-right">Sent</TableHead>
                <TableHead className="text-right">Replies</TableHead><TableHead>Created</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {q.data.map((c) => {
                const enrolled = Object.values(c.stats?.enrollments ?? {}).reduce((a, b) => a + b, 0);
                return (
                  <TableRow key={c.id} className="cursor-pointer" onClick={() => router.push(`/app/campaigns/${c.id}`)}>
                    <TableCell>
                      <Link href={`/app/campaigns/${c.id}`} className="font-medium hover:underline">{c.name}</Link>
                      <div className="text-xs text-muted-foreground">{humanize(c.writing_style)} · {c.steps.length} steps</div>
                    </TableCell>
                    <TableCell><StatusBadge status={c.status} /></TableCell>
                    <TableCell className="text-right tabular-nums">{enrolled}</TableCell>
                    <TableCell className="text-right tabular-nums">{c.stats?.pending_approval ?? 0}</TableCell>
                    <TableCell className="text-right tabular-nums">{c.stats?.sent ?? 0}</TableCell>
                    <TableCell className="text-right tabular-nums">{c.stats?.replies ?? 0}</TableCell>
                    <TableCell className="text-muted-foreground">{fmtDate(c.created_at)}</TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        </Card>
      )}
      {open && <NewCampaignDialog open onOpenChange={setOpen} />}
    </>
  );
}
