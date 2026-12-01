"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { toast } from "sonner";

import { Field } from "@/components/app/common";
import { ListEditor } from "@/components/app/list-editor";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { api, errorMessage } from "@/lib/api";
import { useSession } from "@/lib/session";
import type { ICP } from "@/lib/types";

export const COMPANY_SIZES = ["1-10", "11-50", "51-200", "201-500", "501-1000", "1001-5000", "5001-10000", "10001+"];
export const SENIORITIES = ["owner", "founder", "c_suite", "partner", "vp", "head", "director", "manager", "senior", "entry", "intern"];

type Form = Pick<ICP, "name" | "description" | "industries" | "company_sizes" | "countries" | "job_titles" | "seniorities" | "keywords" | "pain_points" | "buying_signals">;

const EMPTY: Form = { name: "", description: "", industries: [], company_sizes: [], countries: [], job_titles: [], seniorities: [], keywords: [], pain_points: [], buying_signals: [] };

export function IcpEditor({ icp, open, onOpenChange }: { icp?: ICP | null; open: boolean; onOpenChange: (o: boolean) => void }) {
  const qc = useQueryClient();
  const { workspaceId } = useSession();
  const [form, setForm] = useState<Form>(() => (icp ? { ...EMPTY, ...pickForm(icp) } : EMPTY));
  const [busy, setBusy] = useState(false);
  const set = <K extends keyof Form>(k: K, v: Form[K]) => setForm((f) => ({ ...f, [k]: v }));
  const toggle = (k: "company_sizes" | "seniorities", v: string) =>
    set(k, form[k].includes(v) ? form[k].filter((x) => x !== v) : [...form[k], v]);

  async function save() {
    setBusy(true);
    try {
      if (icp) await api(`/icps/${icp.id}`, { method: "PATCH", body: form });
      else await api("/icps", { method: "POST", body: form });
      qc.invalidateQueries({ queryKey: ["icps", workspaceId] });
      toast.success(icp ? "ICP updated" : "ICP created");
      onOpenChange(false);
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
          <DialogTitle>{icp ? "Edit ICP" : "New ICP"}</DialogTitle>
        </DialogHeader>
        <div className="space-y-4">
          <Field label="Name"><Input value={form.name} onChange={(e) => set("name", e.target.value)} /></Field>
          <Field label="Description"><Textarea rows={2} value={form.description} onChange={(e) => set("description", e.target.value)} /></Field>
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Industries" group><ListEditor value={form.industries} onChange={(v) => set("industries", v)} /></Field>
            <Field label="Countries" group><ListEditor value={form.countries} onChange={(v) => set("countries", v)} placeholder="e.g. United States" /></Field>
            <Field label="Job titles" group><ListEditor value={form.job_titles} onChange={(v) => set("job_titles", v)} /></Field>
            <Field label="Keywords" group><ListEditor value={form.keywords} onChange={(v) => set("keywords", v)} /></Field>
          </div>
          <Field label="Company size (employees)" group>
            <div className="flex flex-wrap gap-3">
              {COMPANY_SIZES.map((s) => (
                <label key={s} className="flex items-center gap-1.5 text-sm">
                  <Checkbox checked={form.company_sizes.includes(s)} onCheckedChange={() => toggle("company_sizes", s)} /> {s}
                </label>
              ))}
            </div>
          </Field>
          <Field label="Seniority" group>
            <div className="flex flex-wrap gap-3">
              {SENIORITIES.map((s) => (
                <label key={s} className="flex items-center gap-1.5 text-sm capitalize">
                  <Checkbox checked={form.seniorities.includes(s)} onCheckedChange={() => toggle("seniorities", s)} /> {s.replace("_", "-")}
                </label>
              ))}
            </div>
          </Field>
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Pain points" group><ListEditor value={form.pain_points} onChange={(v) => set("pain_points", v)} /></Field>
            <Field label="Buying signals" group><ListEditor value={form.buying_signals} onChange={(v) => set("buying_signals", v)} /></Field>
          </div>
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>Cancel</Button>
          <Button onClick={save} disabled={busy || !form.name.trim()}>Save</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function pickForm(i: ICP): Form {
  const { name, description, industries, company_sizes, countries, job_titles, seniorities, keywords, pain_points, buying_signals } = i;
  return { name, description: description ?? "", industries, company_sizes, countries, job_titles, seniorities, keywords, pain_points, buying_signals };
}
