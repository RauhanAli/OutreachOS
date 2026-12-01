"use client";

import { useQuery } from "@tanstack/react-query";
import { Plus, Trash2 } from "lucide-react";

import { Field, NativeSelect } from "@/components/app/common";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import { api } from "@/lib/api";
import { humanize } from "@/lib/format";
import type { CampaignStep } from "@/lib/types";

export const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

export interface CampaignSettings {
  writing_style: string;
  sender_name: string;
  sender_email: string;
  reply_to: string;
  daily_limit: number;
  timezone: string;
  send_window_start: number;
  send_window_end: number;
  send_days: number[];
  stop_on_reply: boolean;
}

export function useStyles() {
  return useQuery({ queryKey: ["styles"], queryFn: () => api<{ key: string; description: string }[]>("/campaigns/styles"), staleTime: Infinity });
}

export function CampaignSettingsFields({ value, onChange, showTimezone = true, disabled }: {
  value: CampaignSettings; onChange: (v: CampaignSettings) => void; showTimezone?: boolean; disabled?: boolean;
}) {
  const styles = useStyles();
  const set = <K extends keyof CampaignSettings>(k: K, v: CampaignSettings[K]) => onChange({ ...value, [k]: v });
  const style = styles.data?.find((s) => s.key === value.writing_style);
  return (
    <div className="space-y-4">
      <Field label="Writing style" hint={style?.description}>
        <NativeSelect value={value.writing_style} onChange={(e) => set("writing_style", e.target.value)} disabled={disabled}>
          {(styles.data ?? [{ key: value.writing_style, description: "" }]).map((s) => <option key={s.key} value={s.key}>{humanize(s.key)}</option>)}
        </NativeSelect>
      </Field>
      <div className="grid gap-4 sm:grid-cols-3">
        <Field label="Sender name"><Input value={value.sender_name} onChange={(e) => set("sender_name", e.target.value)} disabled={disabled} /></Field>
        <Field label="Sender email" hint="Blank = workspace default. Must be on a verified sending domain of this workspace."><Input type="email" value={value.sender_email} onChange={(e) => set("sender_email", e.target.value)} disabled={disabled} /></Field>
        <Field label="Reply-to (optional)"><Input type="email" value={value.reply_to} onChange={(e) => set("reply_to", e.target.value)} disabled={disabled} /></Field>
      </div>
      <div className="grid gap-4 sm:grid-cols-4">
        <Field label="Daily limit" hint="Emails per day">
          <Input type="number" min={1} max={500} value={value.daily_limit} onChange={(e) => set("daily_limit", Number(e.target.value) || 1)} disabled={disabled} />
        </Field>
        <Field label="Window start (h)">
          <Input type="number" min={0} max={23} value={value.send_window_start} onChange={(e) => set("send_window_start", Number(e.target.value))} disabled={disabled} />
        </Field>
        <Field label="Window end (h)">
          <Input type="number" min={1} max={24} value={value.send_window_end} onChange={(e) => set("send_window_end", Number(e.target.value))} disabled={disabled} />
        </Field>
        {showTimezone && (
          <Field label="Timezone"><Input value={value.timezone} onChange={(e) => set("timezone", e.target.value)} placeholder="Europe/London" disabled={disabled} /></Field>
        )}
      </div>
      <Field label="Send days" group>
        <div className="flex flex-wrap gap-3">
          {DAYS.map((d, i) => (
            <label key={d} className="flex items-center gap-1.5 text-sm">
              <Checkbox checked={value.send_days.includes(i)} disabled={disabled}
                onCheckedChange={() => set("send_days", value.send_days.includes(i) ? value.send_days.filter((x) => x !== i) : [...value.send_days, i].sort())} />
              {d}
            </label>
          ))}
        </div>
      </Field>
      <label className="flex items-center gap-2 text-sm">
        <Switch checked={value.stop_on_reply} onCheckedChange={(v) => set("stop_on_reply", v)} disabled={disabled} /> Stop the sequence when a contact replies
      </label>
    </div>
  );
}

export function StepsEditor({ steps, onChange, disabled }: { steps: CampaignStep[]; onChange: (s: CampaignStep[]) => void; disabled?: boolean }) {
  const renumber = (s: CampaignStep[]) => s.map((x, i) => ({ ...x, step_number: i + 1 }));
  return (
    <div className="space-y-2">
      {steps.map((s, i) => (
        <div key={i} className="flex items-start gap-2 rounded-lg border p-3">
          <span className="mt-1.5 flex size-6 shrink-0 items-center justify-center rounded-full bg-primary/10 text-xs font-semibold text-primary">{i + 1}</span>
          <div className="grid flex-1 gap-2 sm:grid-cols-[130px_1fr]">
            <Field label={i === 0 ? "Send" : "Wait (days)"}>
              {i === 0 ? <p className="pt-1.5 text-sm text-muted-foreground">On launch</p> : (
                <Input type="number" min={1} max={60} value={s.delay_days} disabled={disabled}
                  onChange={(e) => onChange(steps.map((x, j) => (j === i ? { ...x, delay_days: Number(e.target.value) || 1 } : x)))} />
              )}
            </Field>
            <Field label="Angle (optional)">
              <Input value={s.angle} disabled={disabled} placeholder={i === 0 ? "Lead with the strongest verified signal" : "New angle, e.g. a short case-style point"}
                onChange={(e) => onChange(steps.map((x, j) => (j === i ? { ...x, angle: e.target.value } : x)))} />
            </Field>
          </div>
          {!disabled && steps.length > 1 && (
            <Button variant="ghost" size="icon-sm" className="mt-6" aria-label="Remove step" onClick={() => onChange(renumber(steps.filter((_, j) => j !== i)))}><Trash2 /></Button>
          )}
        </div>
      ))}
      {!disabled && steps.length < 6 && (
        <Button variant="outline" size="sm" onClick={() => onChange(renumber([...steps, { step_number: steps.length + 1, delay_days: 3, angle: "" }]))}>
          <Plus /> Add follow-up
        </Button>
      )}
    </div>
  );
}
