"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, ArrowDownLeft, ArrowUpRight, Inbox as InboxIcon, Send, ShieldAlert } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { toast } from "sonner";

import { AiBadge, DemoBadge, EmptyState, ErrorState, KindBadge, LoadingRows, NativeSelect, PageHeader, SimulatedBadge, StatusBadge } from "@/components/app/common";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Textarea } from "@/components/ui/textarea";
import { api, errorMessage } from "@/lib/api";
import { REPLY_CATEGORIES } from "@/lib/constants";
import { fmtDate, fmtDateTime, fmtPercent, humanize, timeAgo } from "@/lib/format";
import { useSession } from "@/lib/session";
import type { Reply } from "@/lib/types";
import { cn } from "@/lib/utils";

interface InboxList {
  items: Reply[];
  total: number;
  counts: Record<string, number>;
  needs_review: number;
}

function ReplyDetail({ id, onChanged }: { id: string; onChanged: () => void }) {
  const { workspaceId, can } = useSession();
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["reply", workspaceId, id], queryFn: () => api<Reply>(`/inbox/${id}`) });
  const [draft, setDraft] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function act(path: string, body: unknown, msg: string) {
    setBusy(true);
    try {
      await api(`/inbox/${id}/${path}`, { method: "POST", body });
      toast.success(msg);
      qc.invalidateQueries({ queryKey: ["reply", workspaceId, id] });
      qc.invalidateQueries({ queryKey: ["setup", workspaceId] });
      onChanged();
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  if (q.isLoading) return <LoadingRows rows={6} />;
  if (q.isError || !q.data) return <ErrorState error={q.error} retry={() => q.refetch()} />;
  const r = q.data;
  const sent = r.response_status === "sent";
  const canRespond = can("member") && !sent && r.category !== "unsubscribe";
  const text = draft ?? r.suggested_response ?? "";

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-lg font-semibold">{r.contact?.full_name ?? r.from_email}</h2>
            {r.contact?.is_demo && <DemoBadge />}
            {r.simulated && <SimulatedBadge />}
          </div>
          <p className="text-sm text-muted-foreground">
            {r.contact?.title}{r.contact?.company_name && ` · ${r.contact.company_name}`} · {r.from_email}
          </p>
        </div>
        {r.contact && <Button size="sm" variant="outline" render={<Link href={`/app/contacts/${r.contact.id}`} />}>Open contact</Button>}
      </div>

      <Card size="sm" className="bg-muted/30">
        <CardContent className="space-y-2 text-sm">
          <div className="flex flex-wrap items-center gap-2">
            <StatusBadge status={r.category ?? "unclassified"} />
            {r.confidence !== null && <span className="text-xs text-muted-foreground">confidence {fmtPercent(r.confidence, 0)}</span>}
            {r.classification_basis && r.classification_basis !== "human" && (
              r.classification_basis === "rule"
                ? <KindBadge kind="measured" note="Matched a deterministic rule (header or explicit opt-out phrase)." />
                : <AiBadge label="AI classification" />
            )}
            {r.follow_up_date && <span className="text-xs text-muted-foreground">Follow up {fmtDate(r.follow_up_date)}</span>}
          </div>
          {r.classification_reasoning && <p className="text-muted-foreground">{r.classification_reasoning}</p>}
          {can("member") && (
            <div className="flex items-center gap-2 pt-1">
              <span className="text-xs text-muted-foreground">Correct category:</span>
              <NativeSelect className="h-7 w-48 text-xs" value={r.category ?? ""} onChange={(e) => act("classify", { category: e.target.value }, "Reclassified")}>
                {!r.category && <option value="">Unclassified</option>}
                {REPLY_CATEGORIES.map((c) => <option key={c} value={c}>{humanize(c)}</option>)}
              </NativeSelect>
            </div>
          )}
        </CardContent>
      </Card>

      {r.requires_review && !r.handled_at && (
        <Alert>
          <ShieldAlert />
          <AlertTitle>Needs a human</AlertTitle>
          <AlertDescription>{r.review_reason ?? "This reply was not answered automatically."}</AlertDescription>
        </Alert>
      )}
      {r.category === "unsubscribe" && (
        <Alert>
          <AlertTitle>Opt-out honoured</AlertTitle>
          <AlertDescription>This address was added to the suppression list and all sequences to it were stopped. No response is sent.</AlertDescription>
        </Alert>
      )}

      <div className="space-y-3">
        {(r.thread?.length ? r.thread : [{ direction: "in" as const, at: r.received_at, subject: r.subject, body: r.body_text, id: r.id }]).map((t, i) => (
          <div key={i} className={cn("rounded-xl border p-4", t.direction === "in" && "border-primary/30 bg-primary/5", t.direction === "in" && t.id === r.id && "ring-1 ring-primary/40")}>
            <div className="flex items-center gap-2 text-xs text-muted-foreground">
              {t.direction === "out" ? <ArrowUpRight className="size-3.5" /> : <ArrowDownLeft className="size-3.5 text-primary" />}
              <span className="font-medium text-foreground">{t.direction === "out" ? "You" : r.contact?.full_name ?? r.from_email}</span>
              <span>{fmtDateTime(t.at)}</span>
            </div>
            <p className="mt-2 text-sm font-medium">{t.subject}</p>
            <p className="mt-1 text-sm whitespace-pre-wrap text-muted-foreground">{t.body}</p>
          </div>
        ))}
      </div>

      {sent ? (
        <p className="text-sm text-muted-foreground">A response has been sent.</p>
      ) : canRespond ? (
        <div className="space-y-2">
          <div className="flex items-center gap-2">
            <p className="text-sm font-medium">Your response</p>
            {r.suggested_response && <AiBadge label="AI suggestion" />}
          </div>
          {r.needs_human_input?.length > 0 && (
            <div className="rounded-md border border-amber-500/30 bg-amber-500/5 p-2.5 text-xs">
              <p className="flex items-center gap-1.5 font-medium text-amber-800 dark:text-amber-300"><AlertTriangle className="size-3.5" /> Fill these in before sending</p>
              <ul className="mt-1 text-muted-foreground">{r.needs_human_input.map((n) => <li key={n}>• {n}</li>)}</ul>
            </div>
          )}
          <Textarea rows={7} value={text} onChange={(e) => setDraft(e.target.value)} placeholder="Write a response…" />
          <div className="flex gap-2">
            <Button onClick={() => act("respond", { body: text }, "Response sent")} disabled={busy || !text.trim()}><Send /> Send response</Button>
            {!r.handled_at && <Button variant="outline" onClick={() => act("dismiss", {}, "Marked as handled")} disabled={busy}>Mark handled, no reply</Button>}
          </div>
        </div>
      ) : null}
    </div>
  );
}

function InboxInner() {
  const { workspaceId } = useSession();
  const params = useSearchParams();
  const [view, setView] = useState<"review" | "all">(params.get("needs_review") ? "review" : "all");
  const [category, setCategory] = useState("");
  const [selected, setSelected] = useState<string | null>(null);
  const q = useQuery({
    queryKey: ["inbox", workspaceId, view, category],
    queryFn: () => api<InboxList>("/inbox", { query: { needs_review: view === "review" ? true : undefined, category, page_size: 100 } }),
    refetchInterval: 30_000,
  });
  const items = q.data?.items ?? [];
  const current = items.find((r) => r.id === selected) ?? items[0];

  return (
    <>
      <PageHeader title="Inbox" description="Replies classified by the reply agent. Opt-outs are suppressed instantly; uncertain or sensitive replies always wait for you." />
      <div className="mb-4 flex flex-wrap items-center gap-2">
        <Button size="sm" variant={view === "all" ? "secondary" : "ghost"} onClick={() => setView("all")}>All replies</Button>
        <Button size="sm" variant={view === "review" ? "secondary" : "ghost"} onClick={() => setView("review")}>
          Needs review {q.data?.needs_review ? <span className="ml-1 rounded-full bg-primary px-1.5 text-[11px] text-primary-foreground">{q.data.needs_review}</span> : null}
        </Button>
        <NativeSelect className="ml-auto w-52" value={category} onChange={(e) => setCategory(e.target.value)} aria-label="Category">
          <option value="">All categories</option>
          {REPLY_CATEGORIES.map((c) => <option key={c} value={c}>{humanize(c)}{q.data?.counts[c] ? ` (${q.data.counts[c]})` : ""}</option>)}
        </NativeSelect>
      </div>
      {q.isLoading ? <LoadingRows rows={6} /> : q.isError ? <ErrorState error={q.error} retry={() => q.refetch()} /> : !items.length ? (
        <EmptyState icon={InboxIcon} title={view === "review" ? "Nothing needs review" : "No replies yet"}
          description={view === "review" ? "You're all caught up." : "Replies appear here once a campaign is live and your mailbox (IMAP) or inbound webhook is connected."} />
      ) : (
        <div className="grid gap-4 lg:grid-cols-[360px_1fr]">
          <div className="max-h-[75vh] space-y-1 overflow-y-auto rounded-xl border p-1.5">
            {items.map((r) => (
              <button key={r.id} onClick={() => setSelected(r.id)} className={cn("w-full rounded-lg px-3 py-2.5 text-left hover:bg-muted", current?.id === r.id && "bg-muted")}>
                <div className="flex items-center justify-between gap-2">
                  <span className="truncate text-sm font-medium">{r.contact?.full_name ?? r.from_email}</span>
                  <span className="shrink-0 text-xs text-muted-foreground">{timeAgo(r.received_at)}</span>
                </div>
                <p className="truncate text-xs text-muted-foreground">{r.body_text}</p>
                <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
                  <StatusBadge status={r.category ?? "unclassified"} />
                  {r.requires_review && !r.handled_at && <span className="text-[11px] font-medium text-primary">Needs review</span>}
                  {r.response_status === "sent" && <span className="text-[11px] text-muted-foreground">Responded</span>}
                  {r.simulated && <SimulatedBadge />}
                </div>
              </button>
            ))}
          </div>
          <Card><CardContent>{current && <ReplyDetail key={current.id} id={current.id} onChanged={() => q.refetch()} />}</CardContent></Card>
        </div>
      )}
    </>
  );
}

export default function InboxPage() {
  return (
    <Suspense>
      <InboxInner />
    </Suspense>
  );
}
