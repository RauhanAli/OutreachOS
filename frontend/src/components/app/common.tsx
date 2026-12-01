"use client";

import { AlertTriangle, CheckCircle2, FlaskConical, Info, Loader2, ShieldCheck, Sparkles, XCircle } from "lucide-react";
import Link from "next/link";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Progress } from "@/components/ui/progress";
import { Skeleton } from "@/components/ui/skeleton";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";
import { humanize } from "@/lib/format";
import type { EmailStatus, Job, Metric } from "@/lib/types";

export function PageHeader({
  title,
  description,
  actions,
}: {
  title: string;
  description?: React.ReactNode;
  actions?: React.ReactNode;
}) {
  return (
    <div className="mb-6 flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">{title}</h1>
        {description && <p className="mt-1 max-w-2xl text-sm text-muted-foreground">{description}</p>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}

export function EmptyState({
  icon: Icon = Info,
  title,
  description,
  action,
  className,
}: {
  icon?: React.ComponentType<{ className?: string }>;
  title: string;
  description?: React.ReactNode;
  action?: React.ReactNode;
  className?: string;
}) {
  return (
    <div className={cn("flex flex-col items-center justify-center rounded-xl border border-dashed px-6 py-14 text-center", className)}>
      <div className="mb-3 rounded-full bg-muted p-3">
        <Icon className="size-5 text-muted-foreground" />
      </div>
      <p className="font-medium">{title}</p>
      {description && <p className="mt-1 max-w-md text-sm text-muted-foreground">{description}</p>}
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}

export function LoadingRows({ rows = 5, className }: { rows?: number; className?: string }) {
  return (
    <div className={cn("space-y-2", className)}>
      {Array.from({ length: rows }).map((_, i) => (
        <Skeleton key={i} className="h-10 w-full" />
      ))}
    </div>
  );
}

export function ErrorState({ error, retry }: { error: unknown; retry?: () => void }) {
  const msg = error instanceof Error ? error.message : "Something went wrong";
  return (
    <div className="flex items-center justify-between gap-4 rounded-lg border border-destructive/30 bg-destructive/5 p-4 text-sm">
      <div className="flex items-center gap-2 text-destructive">
        <XCircle className="size-4" />
        {msg}
      </div>
      {retry && (
        <Button size="sm" variant="outline" onClick={retry}>
          Retry
        </Button>
      )}
    </div>
  );
}

/* ---- Data-honesty badges ------------------------------------------------------------------------ */

function Hint({ children, tip }: { children: React.ReactElement; tip: string }) {
  return (
    <Tooltip>
      <TooltipTrigger render={children} />
      <TooltipContent className="max-w-xs">{tip}</TooltipContent>
    </Tooltip>
  );
}

export function DemoBadge({ className }: { className?: string }) {
  return (
    <Hint tip="Fictional demo record (reserved .example domain). Never emailed by a real transport.">
      <Badge variant="outline" className={cn("gap-1 border-amber-500/40 bg-amber-500/10 text-amber-700 dark:text-amber-400", className)}>
        <FlaskConical className="size-3" />
        Demo
      </Badge>
    </Hint>
  );
}

export function SimulatedBadge({ className, label = "Simulated" }: { className?: string; label?: string }) {
  return (
    <Hint tip="Produced by the development simulator (no AI model or real email provider involved). Excluded from measured analytics.">
      <Badge variant="outline" className={cn("gap-1 border-sky-500/40 bg-sky-500/10 text-sky-700 dark:text-sky-400", className)}>
        <FlaskConical className="size-3" />
        {label}
      </Badge>
    </Hint>
  );
}

export function AiBadge({ className, label = "AI-generated" }: { className?: string; label?: string }) {
  return (
    <Hint tip="Written by an AI agent. Review before relying on it.">
      <Badge variant="outline" className={cn("gap-1 border-primary/30 bg-primary/5 text-primary", className)}>
        <Sparkles className="size-3" />
        {label}
      </Badge>
    </Hint>
  );
}

export function KindBadge({ kind, note }: { kind: Metric["kind"] | "ai_assessment"; note?: string }) {
  if (kind === "measured")
    return (
      <Hint tip={note ?? "Counted from recorded events."}>
        <span className="inline-flex items-center gap-1 text-[11px] font-medium text-emerald-700 dark:text-emerald-400">
          <ShieldCheck className="size-3" /> Measured
        </span>
      </Hint>
    );
  return (
    <Hint tip={note ?? "Derived with assumptions — treat as an estimate."}>
      <span className="inline-flex items-center gap-1 text-[11px] font-medium text-amber-700 dark:text-amber-400">
        <AlertTriangle className="size-3" /> {kind === "ai_assessment" ? "AI assessment" : "Estimate"}
      </span>
    </Hint>
  );
}

const EMAIL_STATUS: Record<EmailStatus, { label: string; cls: string; tip: string }> = {
  verified: { label: "Verified", cls: "text-emerald-700 dark:text-emerald-400 border-emerald-500/40", tip: "The data provider verified this mailbox." },
  unverified: { label: "Unverified", cls: "text-amber-700 dark:text-amber-400 border-amber-500/40", tip: "Returned without verification. Bounce risk." },
  guessed: { label: "Guessed", cls: "text-orange-700 dark:text-orange-400 border-orange-500/40", tip: "Pattern-derived guess. Not sent to by default." },
  unavailable: { label: "No email", cls: "text-muted-foreground", tip: "The provider had no email for this person." },
  invalid: { label: "Invalid", cls: "text-destructive border-destructive/40", tip: "Known to be undeliverable." },
  demo: { label: "Demo", cls: "text-amber-700 dark:text-amber-400 border-amber-500/40", tip: "Fictional address on a reserved domain." },
};

export function EmailStatusBadge({ status }: { status: EmailStatus }) {
  const s = EMAIL_STATUS[status] ?? EMAIL_STATUS.unavailable;
  return (
    <Hint tip={s.tip}>
      <Badge variant="outline" className={cn("font-normal", s.cls)}>
        {s.label}
      </Badge>
    </Hint>
  );
}

const STATUS_TONE: Record<string, string> = {
  approved: "emerald", active: "emerald", succeeded: "emerald", qualified: "emerald", sent: "emerald", delivered: "emerald",
  won: "emerald", ok: "emerald", interested: "emerald", meeting_requested: "emerald", customer: "emerald", ready: "sky",
  draft: "zinc", new: "zinc", queued: "zinc", nurture: "zinc", completed: "zinc", archived: "zinc", other: "zinc",
  pending_approval: "amber", analyzing: "sky", running: "sky", drafting: "sky", researched: "sky", paused: "amber",
  need_more_info: "sky", follow_up_later: "amber", out_of_office: "zinc", unverified: "amber", contacted: "sky",
  replied: "sky", meeting: "emerald", opportunity: "emerald", meeting_scheduled: "emerald", proposal: "sky",
  failed: "red", rejected: "red", bounced: "red", complained: "red", disqualified: "red", lost: "red", error: "red",
  not_interested: "red", unsubscribe: "red", unsubscribed: "red", stopped: "zinc", cancelled: "zinc", sending: "sky",
  verified: "emerald", pending: "amber", suspended: "red",
};
const TONE_CLS: Record<string, string> = {
  emerald: "bg-emerald-500/10 text-emerald-700 dark:text-emerald-400 border-emerald-500/30",
  sky: "bg-sky-500/10 text-sky-700 dark:text-sky-400 border-sky-500/30",
  amber: "bg-amber-500/10 text-amber-700 dark:text-amber-400 border-amber-500/30",
  red: "bg-red-500/10 text-red-700 dark:text-red-400 border-red-500/30",
  zinc: "bg-muted text-muted-foreground border-border",
};

export function StatusBadge({ status, className }: { status: string | null | undefined; className?: string }) {
  const tone = TONE_CLS[STATUS_TONE[status ?? ""] ?? "zinc"];
  return (
    <Badge variant="outline" className={cn("font-normal", tone, className)}>
      {humanize(status ?? "unknown")}
    </Badge>
  );
}

export function ScorePill({ score }: { score: number | null | undefined }) {
  if (score === null || score === undefined) return <span className="text-xs text-muted-foreground">Not scored</span>;
  const tone = score >= 70 ? "bg-emerald-500" : score >= 45 ? "bg-amber-500" : "bg-zinc-400";
  return (
    <span className="inline-flex items-center gap-1.5 text-sm font-medium tabular-nums">
      <span className={cn("size-2 rounded-full", tone)} />
      {score}
    </span>
  );
}

/* ---- Jobs ---------------------------------------------------------------------------------------- */

export function JobProgress({ job, label }: { job: Job | undefined; label: string }) {
  if (!job) return null;
  const done = job.status === "succeeded";
  const failed = job.status === "failed";
  const pct = job.total ? Math.round((100 * job.progress) / job.total) : done ? 100 : undefined;
  return (
    <div
      className={cn(
        "flex items-center gap-3 rounded-lg border p-3 text-sm",
        failed && "border-destructive/40 bg-destructive/5",
        done && "border-emerald-500/30 bg-emerald-500/5",
      )}
      role="status"
    >
      {failed ? (
        <XCircle className="size-4 shrink-0 text-destructive" />
      ) : done ? (
        <CheckCircle2 className="size-4 shrink-0 text-emerald-600" />
      ) : (
        <Loader2 className="size-4 shrink-0 animate-spin text-primary" />
      )}
      <div className="min-w-0 flex-1">
        <div className="flex items-center justify-between gap-2">
          <span className="font-medium">{label}</span>
          <span className="text-xs text-muted-foreground">
            {failed ? "Failed" : done ? "Done" : job.total ? `${job.progress}/${job.total}` : humanize(job.status)}
          </span>
        </div>
        {!done && !failed && <Progress value={pct ?? null} className="mt-2" />}
        {failed && job.error && <p className="mt-1 text-xs text-destructive">{job.error}</p>}
      </div>
    </div>
  );
}

export function StatCard({
  label,
  value,
  sub,
  metric,
  icon: Icon,
}: {
  label: string;
  value: React.ReactNode;
  sub?: React.ReactNode;
  metric?: Metric;
  icon?: React.ComponentType<{ className?: string }>;
}) {
  return (
    <Card size="sm">
      <CardContent>
        <div className="flex items-center justify-between gap-2">
          <span className="text-xs font-medium text-muted-foreground">{label}</span>
          {Icon && <Icon className="size-4 text-muted-foreground" />}
        </div>
        <div className="mt-2 text-2xl font-semibold tabular-nums tracking-tight">{value}</div>
        <div className="mt-1 flex min-h-4 items-center gap-2 text-xs text-muted-foreground">
          {metric && <KindBadge kind={metric.kind} note={metric.note} />}
          {sub}
        </div>
      </CardContent>
    </Card>
  );
}

export function TagList({ items, empty = "—", max }: { items: string[] | null | undefined; empty?: string; max?: number }) {
  if (!items?.length) return <span className="text-sm text-muted-foreground">{empty}</span>;
  const shown = max ? items.slice(0, max) : items;
  return (
    <div className="flex flex-wrap gap-1">
      {shown.map((t) => (
        <Badge key={t} variant="secondary" className="font-normal">
          {t}
        </Badge>
      ))}
      {max && items.length > max && <span className="text-xs text-muted-foreground">+{items.length - max}</span>}
    </div>
  );
}

export function InlineLink({ href, children }: { href: string; children: React.ReactNode }) {
  return (
    <Link href={href} className="font-medium text-foreground underline-offset-4 hover:underline">
      {children}
    </Link>
  );
}

/**
 * Labelled form control. The label wraps the control so it is programmatically associated (screen readers,
 * click-to-focus). Use `group` for sets of checkboxes, which get a fieldset/legend instead.
 */
export function Field({ label, children, hint, error, group }: {
  label: string; children: React.ReactNode; hint?: string; error?: string; group?: boolean;
}) {
  const help = error ? <p className="text-xs text-destructive">{error}</p> : hint ? <p className="text-xs text-muted-foreground">{hint}</p> : null;
  if (group)
    return (
      <fieldset className="space-y-1.5">
        <legend className="mb-1.5 text-sm font-medium">{label}</legend>
        {children}
        {help}
      </fieldset>
    );
  return (
    <div className="space-y-1.5">
      <label className="block space-y-1.5">
        <span className="block text-sm font-medium">{label}</span>
        {children}
      </label>
      {help}
    </div>
  );
}

export function NativeSelect({ className, ...props }: React.ComponentProps<"select">) {
  return (
    <select
      className={cn(
        "h-8 w-full rounded-lg border border-input bg-transparent px-2.5 text-sm outline-none focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/50 disabled:opacity-50 dark:bg-input/30 [&>option]:bg-popover",
        className,
      )}
      {...props}
    />
  );
}
