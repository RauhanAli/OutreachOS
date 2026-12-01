"use client";

import { useQuery } from "@tanstack/react-query";
import { Copy, Globe, RefreshCw, Trash2 } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { ErrorState, LoadingRows, StatusBadge } from "@/components/app/common";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter,
  AlertDialogHeader, AlertDialogTitle, AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { api, errorMessage } from "@/lib/api";
import { fmtDateTime } from "@/lib/format";
import { useSession } from "@/lib/session";
import type { DnsRecord, SendingDomain } from "@/lib/types";

const PROVIDER_LABEL: Record<string, string> = { resend: "Resend", ses: "Amazon SES", dev_sink: "Development sink" };

function copy(text: string) {
  navigator.clipboard.writeText(text).then(() => toast.success("Copied"), () => toast.error("Couldn't copy"));
}

function RecordsTable({ records }: { records: DnsRecord[] }) {
  return (
    <div className="overflow-x-auto rounded-md border">
      <Table>
        <TableHeader>
          <TableRow><TableHead>Purpose</TableHead><TableHead>Type</TableHead><TableHead>Name / host</TableHead><TableHead>Value</TableHead><TableHead>Status</TableHead></TableRow>
        </TableHeader>
        <TableBody>
          {records.map((r, i) => (
            <TableRow key={`${r.type}-${r.name}-${i}`}>
              <TableCell className="text-xs whitespace-nowrap">{r.purpose ?? "—"}{r.required === false && <span className="text-muted-foreground"> (recommended)</span>}</TableCell>
              <TableCell className="font-mono text-xs">{r.type}{r.priority != null && <span className="text-muted-foreground"> · {r.priority}</span>}</TableCell>
              <TableCell className="max-w-56 font-mono text-xs break-all">
                {r.name} <button type="button" aria-label="Copy name" onClick={() => copy(r.name)} className="text-muted-foreground hover:text-foreground"><Copy className="inline size-3" /></button>
              </TableCell>
              <TableCell className="max-w-72 font-mono text-xs break-all">
                {r.value} <button type="button" aria-label="Copy value" onClick={() => copy(r.value)} className="text-muted-foreground hover:text-foreground"><Copy className="inline size-3" /></button>
                {r.note && <p className="mt-1 font-sans text-muted-foreground">{r.note}</p>}
              </TableCell>
              <TableCell>{r.status ? <StatusBadge status={r.status} /> : <span className="text-xs text-muted-foreground">—</span>}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}

function DomainRow({ d, admin, onChange }: { d: SendingDomain; admin: boolean; onChange: () => void }) {
  const [open, setOpen] = useState(!d.usable && !d.simulated);
  const [busy, setBusy] = useState(false);

  async function run(path: string, method: string, msg: string) {
    setBusy(true);
    try {
      await api(path, { method });
      toast.success(msg);
      onChange();
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-3 rounded-lg border p-4">
      <div className="flex flex-wrap items-center gap-3">
        <Globe className="size-4 text-muted-foreground" />
        <span className="font-medium">{d.domain}</span>
        <StatusBadge status={d.status} />
        {d.simulated && <span className="text-xs text-muted-foreground">simulated (development)</span>}
        <span className="text-xs text-muted-foreground">{PROVIDER_LABEL[d.provider] ?? d.provider}</span>
        <div className="ml-auto flex gap-2">
          <Button size="sm" variant="ghost" onClick={() => setOpen(!open)}>{open ? "Hide DNS records" : "DNS records"}</Button>
          {admin && d.status !== "suspended" && (
            <Button size="sm" variant="outline" disabled={busy} onClick={() => run(`/sending-domains/${d.id}/refresh`, "POST", "Verification checked")}>
              <RefreshCw /> Check now
            </Button>
          )}
          {admin && (
            <AlertDialog>
              <AlertDialogTrigger render={<Button size="sm" variant="ghost" disabled={busy} />}><Trash2 /> Remove</AlertDialogTrigger>
              <AlertDialogContent>
                <AlertDialogHeader>
                  <AlertDialogTitle>Remove {d.domain}?</AlertDialogTitle>
                  <AlertDialogDescription>
                    The identity is deleted from the email provider and campaigns sending from @{d.domain} will pause until it is added and verified again.
                  </AlertDialogDescription>
                </AlertDialogHeader>
                <AlertDialogFooter>
                  <AlertDialogCancel>Cancel</AlertDialogCancel>
                  <AlertDialogAction variant="destructive" onClick={() => run(`/sending-domains/${d.id}`, "DELETE", "Domain removed")}>Remove domain</AlertDialogAction>
                </AlertDialogFooter>
              </AlertDialogContent>
            </AlertDialog>
          )}
        </div>
      </div>
      {!d.usable && d.status === "verified" && (
        <p className="text-xs text-amber-700 dark:text-amber-400">
          Verified with {PROVIDER_LABEL[d.provider] ?? d.provider}, but this deployment sends with a different provider — remove it and add it again.
        </p>
      )}
      {d.status === "pending" && <p className="text-xs text-muted-foreground">Add the records below at your DNS host. Verification usually takes minutes but can take up to 72 hours; we check automatically.</p>}
      {d.status_reason && <p className="text-xs text-muted-foreground">{d.status_reason}</p>}
      {d.last_error && <p className="text-xs text-amber-700 dark:text-amber-400">{d.last_error}</p>}
      <p className="text-xs text-muted-foreground">
        {d.verified_at ? `Verified ${fmtDateTime(d.verified_at)}` : `Added ${fmtDateTime(d.created_at)}`}
        {d.last_checked_at && ` · last checked ${fmtDateTime(d.last_checked_at)}`}
      </p>
      {open && d.dns_records.length > 0 && <RecordsTable records={d.dns_records} />}
    </div>
  );
}

export function SendingDomainsCard() {
  const { workspaceId, can } = useSession();
  const admin = can("admin");
  const [domain, setDomain] = useState("");
  const [adding, setAdding] = useState(false);
  const q = useQuery({
    queryKey: ["sending-domains", workspaceId],
    queryFn: () => api<{ transport: string; items: SendingDomain[] }>("/sending-domains"),
  });

  async function add() {
    setAdding(true);
    try {
      await api("/sending-domains", { method: "POST", body: { domain } });
      setDomain("");
      toast.success("Domain added — now add the DNS records");
      q.refetch();
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setAdding(false);
    }
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>Sending domains</CardTitle>
        <CardDescription>
          Emails can only be sent from addresses on a domain this workspace has verified. Verification is checked by the server immediately before every send;
          a domain that stops verifying, or is suspended, pauses sending from it. Use a dedicated subdomain (for example outreach.yourcompany.com) to protect your main domain.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {admin && (
          <div className="flex flex-col gap-2 sm:flex-row">
            <Input placeholder="outreach.yourcompany.com" value={domain} onChange={(e) => setDomain(e.target.value)}
                   onKeyDown={(e) => { if (e.key === "Enter" && domain.trim()) add(); }} />
            <Button disabled={!domain.trim() || adding} onClick={add}>Add domain</Button>
          </div>
        )}
        {q.isLoading ? <LoadingRows /> : q.isError ? <ErrorState error={q.error} retry={() => q.refetch()} /> : (
          <div className="space-y-3">
            {q.data?.items.map((d) => <DomainRow key={d.id} d={d} admin={admin} onChange={() => q.refetch()} />)}
            {!q.data?.items.length && <p className="text-sm text-muted-foreground">No sending domains yet.{admin ? " Add one to start sending." : " Ask an admin to add one."}</p>}
          </div>
        )}
      </CardContent>
    </Card>
  );
}
