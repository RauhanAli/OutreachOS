"use client";

import { ExternalLink, FileSearch, Lightbulb, Quote, ShieldAlert } from "lucide-react";

import { AiBadge, SimulatedBadge, StatusBadge } from "@/components/app/common";
import { Badge } from "@/components/ui/badge";
import { fmtDateTime, fmtPercent, hostname, humanize } from "@/lib/format";
import type { Research } from "@/lib/types";

/** Renders a research run with its evidence: every signal shows its verified quote and source link. */
export function ResearchView({ research }: { research: Research }) {
  const r = research;
  const sources = r.sources?.filter((s) => s.url) ?? [];
  const sourceErrors = r.sources?.filter((s) => s.error) ?? [];
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
        <StatusBadge status={r.status} />
        <AiBadge label="AI research" />
        {r.simulated && <SimulatedBadge />}
        <span>{fmtDateTime(r.created_at)}</span>
        {r.confidence !== null && <span>· Confidence {fmtPercent(r.confidence, 0)}</span>}
      </div>
      {r.error && <p className="text-sm text-destructive">{r.error}</p>}
      {r.what_they_do && (
        <div>
          <p className="text-xs font-medium tracking-wide text-muted-foreground uppercase">What they do</p>
          <p className="mt-1 text-sm">{r.what_they_do}</p>
        </div>
      )}
      {r.summary && (
        <div>
          <p className="text-xs font-medium tracking-wide text-muted-foreground uppercase">Summary</p>
          <p className="mt-1 text-sm">{r.summary}</p>
        </div>
      )}
      <div>
        <p className="flex items-center gap-1.5 text-xs font-medium tracking-wide text-muted-foreground uppercase">
          <FileSearch className="size-3.5" /> Verified signals ({r.signals?.length ?? 0})
        </p>
        {r.signals?.length ? (
          <ul className="mt-2 space-y-2">
            {r.signals.map((s) => (
              <li key={s.id} className="rounded-lg border p-3">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge variant="secondary" className="font-normal">{humanize(s.type)}</Badge>
                  <span className="text-sm font-medium">{s.description}</span>
                </div>
                <p className="mt-2 flex gap-1.5 text-sm text-muted-foreground italic">
                  <Quote className="mt-0.5 size-3.5 shrink-0 text-primary not-italic" />“{s.quote}”
                </p>
                <a href={s.source_url} target="_blank" rel="noreferrer noopener" className="mt-1.5 inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground">
                  <ExternalLink className="size-3" /> {hostname(s.source_url)}
                </a>
              </li>
            ))}
          </ul>
        ) : (
          <p className="mt-2 text-sm text-muted-foreground">No verifiable buying signals were found in the sources.</p>
        )}
        {r.discarded_signals > 0 && (
          <p className="mt-2 flex items-center gap-1.5 text-xs text-muted-foreground">
            <ShieldAlert className="size-3.5" /> {r.discarded_signals} proposed signal{r.discarded_signals === 1 ? "" : "s"} discarded because the quote could not be found in the cited source.
          </p>
        )}
      </div>
      {r.need_hypotheses?.length > 0 && (
        <div>
          <p className="flex items-center gap-1.5 text-xs font-medium tracking-wide text-muted-foreground uppercase">
            <Lightbulb className="size-3.5" /> Need hypotheses
          </p>
          <ul className="mt-2 space-y-1.5 text-sm">
            {r.need_hypotheses.map((h, i) => (
              <li key={i} className="flex gap-2">
                <span className="text-muted-foreground">•</span>
                <span>
                  {h.hypothesis} <span className="text-xs text-muted-foreground">(based on {h.signal_ids.join(", ")})</span>
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}
      {(sources.length > 0 || sourceErrors.length > 0) && (
        <div>
          <p className="text-xs font-medium tracking-wide text-muted-foreground uppercase">Sources ({sources.length})</p>
          <ul className="mt-2 space-y-1 text-xs">
            {sources.map((s) => (
              <li key={s.url}>
                <a href={s.url} target="_blank" rel="noreferrer noopener" className="inline-flex items-center gap-1 text-muted-foreground hover:text-foreground">
                  <ExternalLink className="size-3" /> {s.title || s.url} {s.kind && <span className="opacity-70">· {s.kind}</span>}
                </a>
              </li>
            ))}
            {sourceErrors.map((s, i) => (
              <li key={i} className="text-muted-foreground">Could not fetch: {s.error}</li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
