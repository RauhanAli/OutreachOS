"use client";

import { AlertTriangle, Check, ExternalLink, MessageSquareReply, Pencil, Quote, X } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { toast } from "sonner";

import { AiBadge, DemoBadge, SimulatedBadge, StatusBadge } from "@/components/app/common";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { api, errorMessage } from "@/lib/api";
import { fmtDateTime, hostname } from "@/lib/format";
import type { EmailMessage } from "@/lib/types";

/** Development-only: inject a reply to a sent message to exercise the reply pipeline (stored as simulated). */
function SimulateReply({ message, onDone }: { message: EmailMessage; onDone: () => void }) {
  const [open, setOpen] = useState(false);
  const [body, setBody] = useState("Thanks — this is timely. Could you send over pricing and a couple of times next week?");
  const [busy, setBusy] = useState(false);
  async function send() {
    setBusy(true);
    try {
      await api("/inbox/simulate", { method: "POST", body: { message_id: message.id, body } });
      toast.success("Simulated reply injected — it will appear in the Inbox once classified");
      setOpen(false);
      onDone();
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <Button size="sm" variant="ghost" onClick={() => setOpen(true)}><MessageSquareReply /> Simulate reply</Button>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="sm:max-w-lg">
          <DialogHeader>
            <DialogTitle>Simulate a reply (development)</DialogTitle>
            <DialogDescription>Injects an inbound reply to test classification, opt-out handling and suggested responses. Labelled simulated and excluded from analytics.</DialogDescription>
          </DialogHeader>
          <Textarea rows={5} value={body} onChange={(e) => setBody(e.target.value)} />
          <div className="flex flex-wrap gap-1.5">
            {["Please remove me from your list.", "I'm out of the office until Monday.", "Not a fit for us, thanks.", "Interested — can we talk Thursday?"].map((t) => (
              <Button key={t} size="xs" variant="outline" onClick={() => setBody(t)}>{t.slice(0, 28)}…</Button>
            ))}
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setOpen(false)}>Cancel</Button>
            <Button onClick={send} disabled={busy || !body.trim()}>Inject reply</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}

export function MessageCard({
  message, selected, onSelect, onChanged, canEdit, allowSimulate,
}: {
  message: EmailMessage; selected?: boolean; onSelect?: (v: boolean) => void; onChanged: () => void; canEdit: boolean; allowSimulate?: boolean;
}) {
  const m = message;
  const [editing, setEditing] = useState(false);
  const [subject, setSubject] = useState(m.subject);
  const [body, setBody] = useState(m.body_text);
  const [busy, setBusy] = useState(false);
  const pending = m.status === "pending_approval";
  const reviewable = pending || m.status === "approved" || m.status === "rejected";

  async function review(action: "approve" | "reject" | "edit") {
    setBusy(true);
    try {
      await api(`/campaigns/messages/${m.id}/review`, {
        method: "POST", body: action === "edit" ? { action, subject, body_text: body } : { action },
      });
      toast.success(action === "approve" ? "Approved" : action === "reject" ? "Rejected" : "Saved");
      setEditing(false);
      onChanged();
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card size="sm" className={selected ? "ring-2 ring-primary" : undefined}>
      <CardContent className="grid gap-4 lg:grid-cols-[1fr_300px]">
        <div className="min-w-0 space-y-3">
          <div className="flex flex-wrap items-center gap-2 text-sm">
            {pending && onSelect && canEdit && <Checkbox checked={!!selected} onCheckedChange={(v) => onSelect(!!v)} aria-label="Select email" />}
            {m.contact && <Link href={`/app/contacts/${m.contact.id}`} className="font-medium hover:underline">{m.contact.full_name}</Link>}
            <span className="text-muted-foreground">{m.to_email}</span>
            {m.contact?.is_demo && <DemoBadge />}
            <span className="text-xs text-muted-foreground">· Step {m.step_number}</span>
            <StatusBadge status={m.status} />
            {m.generated_by_ai && <AiBadge />}
            {m.simulated && <SimulatedBadge />}
          </div>
          {editing ? (
            <div className="space-y-2">
              <Input value={subject} onChange={(e) => setSubject(e.target.value)} aria-label="Subject" />
              <Textarea rows={10} value={body} onChange={(e) => setBody(e.target.value)} aria-label="Body" />
            </div>
          ) : (
            <div className="rounded-lg border bg-background p-4">
              <p className="text-sm font-medium">{m.subject}</p>
              <p className="mt-2 text-sm whitespace-pre-wrap text-muted-foreground">{m.body_text}</p>
            </div>
          )}
          {m.error && <p className="text-xs text-destructive">{m.error}</p>}
          {m.sent_at && <p className="text-xs text-muted-foreground">Sent {fmtDateTime(m.sent_at)}</p>}
          {canEdit && (
            <div className="flex flex-wrap gap-2">
              {editing ? (
                <>
                  <Button size="sm" onClick={() => review("edit")} disabled={busy}>Save edits</Button>
                  <Button size="sm" variant="outline" onClick={() => { setEditing(false); setSubject(m.subject); setBody(m.body_text); }}>Cancel</Button>
                </>
              ) : reviewable ? (
                <>
                  {m.status !== "approved" && <Button size="sm" onClick={() => review("approve")} disabled={busy}><Check /> Approve</Button>}
                  <Button size="sm" variant="outline" onClick={() => setEditing(true)}><Pencil /> Edit</Button>
                  {m.status !== "rejected" && <Button size="sm" variant="ghost" onClick={() => review("reject")} disabled={busy}><X /> Reject</Button>}
                </>
              ) : null}
              {allowSimulate && m.sent_at && <SimulateReply message={m} onDone={onChanged} />}
            </div>
          )}
        </div>
        <div className="space-y-3 border-t pt-3 lg:border-t-0 lg:border-l lg:pt-0 lg:pl-4">
          {m.quality_flags?.length > 0 && (
            <div className="rounded-md border border-amber-500/30 bg-amber-500/5 p-2.5">
              <p className="flex items-center gap-1.5 text-xs font-medium text-amber-800 dark:text-amber-300"><AlertTriangle className="size-3.5" /> Quality checks</p>
              <ul className="mt-1 space-y-0.5 text-xs text-muted-foreground">{m.quality_flags.map((f) => <li key={f}>• {f}</li>)}</ul>
            </div>
          )}
          <div>
            <p className="text-xs font-medium tracking-wide text-muted-foreground uppercase">Evidence used</p>
            {m.personalization?.length ? (
              <ul className="mt-2 space-y-2">
                {m.personalization.map((p, i) => (
                  <li key={i} className="rounded-md bg-muted/50 p-2.5 text-xs">
                    <p className="font-medium">{p.claim}</p>
                    <p className="mt-1 flex gap-1 text-muted-foreground italic"><Quote className="size-3 shrink-0 not-italic" />“{p.quote}”</p>
                    <a href={p.source_url} target="_blank" rel="noreferrer noopener" className="mt-1 inline-flex items-center gap-1 text-muted-foreground hover:text-foreground">
                      <ExternalLink className="size-3" />{hostname(p.source_url)}
                    </a>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="mt-1 text-xs text-muted-foreground">No verified signals were used. This email is not personalised to the company.</p>
            )}
          </div>
        </div>
      </CardContent>
    </Card>
  );
}
