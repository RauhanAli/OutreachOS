"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, ExternalLink, Globe, Plus, Trash2 } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { toast } from "sonner";

import { AiBadge, ErrorState, Field, JobProgress, LoadingRows, SimulatedBadge, StatusBadge } from "@/components/app/common";
import { ListEditor } from "@/components/app/list-editor";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { api, errorMessage } from "@/lib/api";
import { fmtDateTime, hostname } from "@/lib/format";
import { useJob } from "@/lib/hooks";
import { useSession } from "@/lib/session";
import type { BusinessProfile, Job } from "@/lib/types";

type Editable = Pick<BusinessProfile, "overview" | "value_proposition" | "products_services" | "target_industries" | "customer_types" | "positioning" | "differentiators" | "customer_pain_points">;

function AnalyzeForm({ initial, onStarted }: { initial?: BusinessProfile | null; onStarted: (job: Job) => void }) {
  const [url, setUrl] = useState(initial?.website_url ?? "");
  const [description, setDescription] = useState(initial?.user_description ?? "");
  const [products, setProducts] = useState(initial?.user_products ?? "");
  const [market, setMarket] = useState(initial?.user_target_market ?? "");
  const [busy, setBusy] = useState(false);
  const { can } = useSession();

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    try {
      const r = await api<{ job: Job }>("/business-profile/analyze", {
        method: "POST", body: { website_url: url, description, products, target_market: market },
      });
      onStarted(r.job);
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="space-y-4">
      <Field label="Company website" hint="We read your public pages (respecting robots.txt) to draft your profile.">
        <div className="relative">
          <Globe className="pointer-events-none absolute top-2 left-2.5 size-4 text-muted-foreground" />
          <Input className="pl-8" placeholder="https://yourcompany.com" value={url} onChange={(e) => setUrl(e.target.value)} required />
        </div>
      </Field>
      <Field label="What do you sell? (optional)" hint="Anything the website doesn't say clearly. Your words take priority over the AI's reading.">
        <Textarea rows={3} value={description} onChange={(e) => setDescription(e.target.value)} />
      </Field>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Key products (optional)">
          <Textarea rows={2} value={products} onChange={(e) => setProducts(e.target.value)} />
        </Field>
        <Field label="Target market (optional)">
          <Textarea rows={2} value={market} onChange={(e) => setMarket(e.target.value)} />
        </Field>
      </div>
      <Button type="submit" disabled={busy || !url.trim() || !can("member")}>
        {initial ? "Re-analyse website" : "Analyse my business"}
      </Button>
    </form>
  );
}

function ProfileEditor({ profile }: { profile: BusinessProfile }) {
  const qc = useQueryClient();
  const { workspaceId, can } = useSession();
  const [form, setForm] = useState<Editable>(() => pick(profile));
  const [saving, setSaving] = useState(false);
  const dirty = JSON.stringify(form) !== JSON.stringify(pick(profile));
  const readOnly = !can("member");

  const set = <K extends keyof Editable>(k: K, v: Editable[K]) => setForm((f) => ({ ...f, [k]: v }));

  async function save(approve = false) {
    setSaving(true);
    try {
      let p = profile;
      if (dirty) p = await api<BusinessProfile>("/business-profile", { method: "PATCH", body: form });
      if (approve) p = await api<BusinessProfile>("/business-profile/approve", { method: "POST" });
      qc.setQueryData(["profile", workspaceId], p);
      qc.invalidateQueries({ queryKey: ["setup", workspaceId] });
      toast.success(approve ? "Business profile approved" : "Profile saved");
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="space-y-5">
      <Field label="Overview">
        <Textarea rows={3} value={form.overview ?? ""} onChange={(e) => set("overview", e.target.value)} disabled={readOnly} />
      </Field>
      <Field label="Value proposition">
        <Textarea rows={2} value={form.value_proposition ?? ""} onChange={(e) => set("value_proposition", e.target.value)} disabled={readOnly} />
      </Field>
      <div className="space-y-2">
        <p className="text-sm font-medium">Products & services</p>
        {form.products_services.map((p, i) => (
          <div key={i} className="flex gap-2">
            <Input className="w-1/3" value={p.name} placeholder="Name" disabled={readOnly}
              onChange={(e) => set("products_services", form.products_services.map((x, j) => (j === i ? { ...x, name: e.target.value } : x)))} />
            <Input value={p.description} placeholder="Description" disabled={readOnly}
              onChange={(e) => set("products_services", form.products_services.map((x, j) => (j === i ? { ...x, description: e.target.value } : x)))} />
            {!readOnly && (
              <Button variant="ghost" size="icon" aria-label="Remove product" onClick={() => set("products_services", form.products_services.filter((_, j) => j !== i))}>
                <Trash2 />
              </Button>
            )}
          </div>
        ))}
        {!readOnly && (
          <Button variant="outline" size="sm" onClick={() => set("products_services", [...form.products_services, { name: "", description: "" }])}>
            <Plus /> Add product
          </Button>
        )}
      </div>
      <div className="grid gap-5 md:grid-cols-2">
        <Field label="Target industries" group><ListEditor value={form.target_industries} onChange={(v) => set("target_industries", v)} disabled={readOnly} /></Field>
        <Field label="Customer types" group><ListEditor value={form.customer_types} onChange={(v) => set("customer_types", v)} disabled={readOnly} /></Field>
        <Field label="Differentiators" group><ListEditor value={form.differentiators} onChange={(v) => set("differentiators", v)} disabled={readOnly} /></Field>
        <Field label="Customer pain points" group><ListEditor value={form.customer_pain_points} onChange={(v) => set("customer_pain_points", v)} disabled={readOnly} /></Field>
      </div>
      <Field label="Positioning">
        <Textarea rows={2} value={form.positioning ?? ""} onChange={(e) => set("positioning", e.target.value)} disabled={readOnly} />
      </Field>
      {!readOnly && (
        <div className="flex flex-wrap gap-2 border-t pt-4">
          {profile.status !== "approved" ? (
            <Button onClick={() => save(true)} disabled={saving}>
              <CheckCircle2 /> {dirty ? "Save & approve" : "Approve profile"}
            </Button>
          ) : null}
          <Button variant="outline" onClick={() => save(false)} disabled={saving || !dirty}>Save changes</Button>
        </div>
      )}
    </div>
  );
}

function pick(p: BusinessProfile): Editable {
  return {
    overview: p.overview ?? "", value_proposition: p.value_proposition ?? "", products_services: p.products_services ?? [],
    target_industries: p.target_industries ?? [], customer_types: p.customer_types ?? [], positioning: p.positioning ?? "",
    differentiators: p.differentiators ?? [], customer_pain_points: p.customer_pain_points ?? [],
  };
}

export function BusinessProfilePanel({ welcome }: { welcome?: boolean }) {
  const { workspaceId } = useSession();
  const qc = useQueryClient();
  const [jobId, setJobId] = useState<string | null>(null);
  const [reanalyse, setReanalyse] = useState(false);
  const q = useQuery({ queryKey: ["profile", workspaceId], queryFn: () => api<BusinessProfile | null>("/business-profile") });
  const job = useJob(jobId, {
    onDone: () => {
      qc.invalidateQueries({ queryKey: ["profile", workspaceId] });
      toast.success("Analysis complete — review and approve your profile");
      setJobId(null);
      setReanalyse(false);
    },
    onError: (j) => {
      qc.invalidateQueries({ queryKey: ["profile", workspaceId] });
      toast.error(j.error ?? "Analysis failed");
    },
  });

  if (q.isLoading) return <LoadingRows rows={6} />;
  if (q.isError) return <ErrorState error={q.error} retry={() => q.refetch()} />;
  const p = q.data;
  const analysing = !!jobId && job?.status !== "failed";

  return (
    <div className="grid gap-6 lg:grid-cols-[1fr_300px]">
      <div className="space-y-4">
        {welcome && !p && (
          <Alert>
            <CheckCircle2 />
            <AlertTitle>Welcome to OutreachOS</AlertTitle>
            <AlertDescription>Start by teaching OutreachOS about your business. It takes about a minute.</AlertDescription>
          </Alert>
        )}
        {jobId && <JobProgress job={job} label="Analysing your website" />}
        {p?.status === "failed" && !jobId && (
          <Alert variant="destructive">
            <AlertTitle>Analysis failed</AlertTitle>
            <AlertDescription>{p.error ?? "Unknown error"} — check the URL or add a description, then try again.</AlertDescription>
          </Alert>
        )}
        <Card>
          <CardHeader>
            <div className="flex flex-wrap items-center gap-2">
              <CardTitle>Business profile</CardTitle>
              {p && <StatusBadge status={p.status} />}
              {p?.overview && <AiBadge label="AI draft" />}
              {p?.simulated && <SimulatedBadge />}
            </div>
            <CardDescription>
              {p?.status === "approved"
                ? `Approved ${fmtDateTime(p.approved_at)}. Every agent uses this profile as context.`
                : "Agents use this profile to generate ICPs, research prospects and write emails. Review it carefully, then approve."}
            </CardDescription>
          </CardHeader>
          <CardContent>
            {!p || reanalyse || (p.status === "failed" && !jobId) ? (
              <AnalyzeForm initial={p} onStarted={(j) => setJobId(j.id)} />
            ) : analysing || p.status === "analyzing" ? (
              <LoadingRows rows={5} />
            ) : (
              <ProfileEditor key={p.updated_at} profile={p} />
            )}
          </CardContent>
        </Card>
      </div>
      <div className="space-y-4">
        {p && (
          <Card size="sm">
            <CardHeader>
              <CardTitle>Sources read</CardTitle>
              <CardDescription>Pages the Business Analysis agent used.</CardDescription>
            </CardHeader>
            <CardContent className="space-y-1.5 text-sm">
              {p.sources?.filter((s) => s.url).length ? (
                p.sources.filter((s) => s.url).map((s) => (
                  <a key={s.url} href={s.url} target="_blank" rel="noreferrer noopener" className="flex items-center gap-1.5 truncate text-muted-foreground hover:text-foreground">
                    <ExternalLink className="size-3 shrink-0" /> <span className="truncate">{s.title || hostname(s.url) + new URL(s.url).pathname}</span>
                  </a>
                ))
              ) : (
                <p className="text-muted-foreground">No pages fetched yet.</p>
              )}
              {!reanalyse && p.status !== "analyzing" && (
                <Button variant="outline" size="sm" className="mt-2" onClick={() => setReanalyse(true)}>Re-analyse</Button>
              )}
            </CardContent>
          </Card>
        )}
        {p?.status === "approved" && (
          <Card size="sm">
            <CardHeader>
              <CardTitle>Next step</CardTitle>
              <CardDescription>Generate Ideal Customer Profiles from this profile.</CardDescription>
            </CardHeader>
            <CardContent>
              <Button className="w-full" render={<Link href="/app/find-leads" />}>Go to Find Leads</Button>
            </CardContent>
          </Card>
        )}
      </div>
    </div>
  );
}
