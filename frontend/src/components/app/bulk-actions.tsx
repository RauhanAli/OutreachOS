"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { toast } from "sonner";

import { Field, JobProgress, NativeSelect } from "@/components/app/common";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { api, errorMessage } from "@/lib/api";
import { useJob } from "@/lib/hooks";
import { useSession } from "@/lib/session";
import type { Campaign, ICP, Job } from "@/lib/types";

/** Research & qualify selected contacts and/or companies (prospect graph), with live job progress. */
export function ResearchDialog({ open, onOpenChange, contactIds = [], companyIds = [] }: {
  open: boolean; onOpenChange: (o: boolean) => void; contactIds?: string[]; companyIds?: string[];
}) {
  const qc = useQueryClient();
  const { workspaceId } = useSession();
  const icps = useQuery({ queryKey: ["icps", workspaceId], queryFn: () => api<ICP[]>("/icps"), enabled: open });
  const approved = icps.data?.filter((i) => i.status === "approved") ?? [];
  const [icpId, setIcpId] = useState("");
  const [force, setForce] = useState(false);
  const [jobId, setJobId] = useState<string | null>(null);
  const job = useJob(jobId, {
    onDone: (j) => {
      const r = j.result as { processed?: number; failed?: number } | null;
      toast.success(`Research complete: ${r?.processed ?? 0} qualified${r?.failed ? `, ${r.failed} failed` : ""}`);
      for (const k of ["contacts", "companies", "research", "contact", "company"]) qc.invalidateQueries({ queryKey: [k] });
      qc.invalidateQueries({ queryKey: ["setup", workspaceId] });
    },
    onError: (j) => toast.error(j.error ?? "Research failed"),
  });
  const sel = icpId || approved[0]?.id || "";
  const running = !!jobId && job?.status !== "succeeded" && job?.status !== "failed";

  async function start() {
    try {
      const r = await api<{ job: Job }>("/research", { method: "POST", body: { contact_ids: contactIds, company_ids: companyIds, icp_id: sel || null, force } });
      setJobId(r.job.id);
    } catch (e) {
      toast.error(errorMessage(e));
    }
  }

  return (
    <Dialog open={open} onOpenChange={(o) => { onOpenChange(o); if (!o) setJobId(null); }}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Research & qualify</DialogTitle>
          <DialogDescription>
            The research agent reads each company&apos;s website and search results, keeps only signals whose quotes appear in the cited
            source, and then scores every contact against the ICP.
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-4">
          <p className="text-sm">
            {contactIds.length > 0 && <><b>{contactIds.length}</b> contact{contactIds.length === 1 ? "" : "s"}</>}
            {contactIds.length > 0 && companyIds.length > 0 && " and "}
            {companyIds.length > 0 && <><b>{companyIds.length}</b> compan{companyIds.length === 1 ? "y" : "ies"} (all their contacts)</>} selected.
          </p>
          <Field label="Score against ICP">
            <NativeSelect value={sel} onChange={(e) => setIcpId(e.target.value)}>
              {!approved.length && <option value="">No approved ICP (score without ICP match)</option>}
              {approved.map((i) => <option key={i.id} value={i.id}>{i.name}</option>)}
            </NativeSelect>
          </Field>
          <label className="flex items-center gap-2 text-sm">
            <Checkbox checked={force} onCheckedChange={(v) => setForce(!!v)} /> Re-research companies researched in the last 30 days
          </label>
          {jobId && <JobProgress job={job} label="Researching & scoring" />}
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>{job?.status === "succeeded" ? "Close" : "Cancel"}</Button>
          {job?.status !== "succeeded" && <Button onClick={start} disabled={running}>{running ? "Running…" : "Start research"}</Button>}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

/** Enroll selected contacts in a draft/paused/active campaign. */
export function EnrollDialog({ open, onOpenChange, contactIds }: { open: boolean; onOpenChange: (o: boolean) => void; contactIds: string[] }) {
  const qc = useQueryClient();
  const { workspaceId } = useSession();
  const campaigns = useQuery({ queryKey: ["campaigns", workspaceId], queryFn: () => api<Campaign[]>("/campaigns"), enabled: open });
  const options = campaigns.data?.filter((c) => c.status !== "completed") ?? [];
  const [cid, setCid] = useState("");
  const [busy, setBusy] = useState(false);
  const sel = cid || options[0]?.id || "";

  async function enroll() {
    setBusy(true);
    try {
      const r = await api<{ added: number; skipped: { contact_id: string; reason: string }[] }>(`/campaigns/${sel}/enroll`, {
        method: "POST", body: { contact_ids: contactIds },
      });
      const reasons = [...new Set(r.skipped?.map((s) => s.reason))].join("; ");
      toast.success(`Enrolled ${r.added} contact${r.added === 1 ? "" : "s"}`, {
        description: r.skipped?.length ? `${r.skipped.length} skipped: ${reasons}` : "Next: generate drafts on the campaign page.",
      });
      qc.invalidateQueries({ queryKey: ["campaign", sel] });
      qc.invalidateQueries({ queryKey: ["campaigns", workspaceId] });
      onOpenChange(false);
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Add to campaign</DialogTitle>
          <DialogDescription>
            Contacts without a usable email, on the suppression list, or already enrolled are skipped automatically.
          </DialogDescription>
        </DialogHeader>
        {options.length ? (
          <Field label="Campaign">
            <NativeSelect value={sel} onChange={(e) => setCid(e.target.value)}>
              {options.map((c) => <option key={c.id} value={c.id}>{c.name} ({c.status.replace("_", " ")})</option>)}
            </NativeSelect>
          </Field>
        ) : (
          <p className="text-sm text-muted-foreground">No campaigns yet. Create one on the Campaigns page first.</p>
        )}
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>Cancel</Button>
          <Button onClick={enroll} disabled={!sel || busy}>Enroll {contactIds.length}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
