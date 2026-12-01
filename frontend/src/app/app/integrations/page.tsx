"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, Circle, Globe, Plug, RefreshCw, XCircle } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { ErrorState, Field, LoadingRows, PageHeader, StatusBadge } from "@/components/app/common";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { api, errorMessage } from "@/lib/api";
import { humanize, timeAgo } from "@/lib/format";
import { useSession } from "@/lib/session";

interface Integration {
  provider: string;
  kind: string;
  label: string;
  description: string;
  secrets: string[];
  config: string[];
  help: string;
  connected: boolean;
  platform_configured: boolean;
  status: string | null;
  last_error: string | null;
  last_checked_at: string | null;
  config_values: Record<string, string | number>;
}
interface Platform { provider: string; label: string; kind: string; configured: boolean; env: string; mode?: string }
interface DomainCheck { domain: string; all_ok: boolean; checks: { record: string; ok: boolean; found: string[]; host: string; guidance: string }[]; advice: string[] }

function ConnectDialog({ item, onClose }: { item: Integration; onClose: () => void }) {
  const qc = useQueryClient();
  const { workspaceId } = useSession();
  const [secrets, setSecrets] = useState<Record<string, string>>({});
  const [config, setConfig] = useState<Record<string, string>>(
    Object.fromEntries(item.config.map((k) => [k, String(item.config_values[k] ?? (k === "port" ? 993 : ""))])),
  );
  const [busy, setBusy] = useState(false);
  async function save() {
    setBusy(true);
    try {
      const r = await api<{ status: string; last_error: string | null }>(`/integrations/${item.provider}`, {
        method: "PUT", body: { secrets, config: Object.fromEntries(Object.entries(config).map(([k, v]) => [k, k === "port" ? Number(v) : v])) },
      });
      qc.invalidateQueries({ queryKey: ["integrations", workspaceId] });
      qc.invalidateQueries({ queryKey: ["providers", workspaceId] });
      if (r.status === "ok") toast.success(`${item.label} connected and verified`);
      else toast.warning(`${item.label} saved, but the connection test failed`, { description: r.last_error ?? undefined });
      onClose();
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Connect {item.label}</DialogTitle>
          <DialogDescription>{item.help}</DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          {item.config.map((k) => (
            <Field key={k} label={humanize(k)}><Input value={config[k] ?? ""} onChange={(e) => setConfig({ ...config, [k]: e.target.value })} /></Field>
          ))}
          {item.secrets.map((k) => (
            <Field key={k} label={humanize(k)} hint={item.connected ? "Leave blank to keep the saved value." : "Encrypted at rest. Never shown again after saving."}>
              <Input type="password" autoComplete="off" value={secrets[k] ?? ""} onChange={(e) => setSecrets({ ...secrets, [k]: e.target.value })} />
            </Field>
          ))}
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={onClose}>Cancel</Button>
          <Button onClick={save} disabled={busy}>{busy ? "Testing…" : "Save & test"}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function DomainChecker() {
  const [domain, setDomain] = useState("");
  const [result, setResult] = useState<DomainCheck | null>(null);
  const [busy, setBusy] = useState(false);
  async function check() {
    setBusy(true);
    try {
      setResult(await api<DomainCheck>(`/integrations/domain-check/${encodeURIComponent(domain.trim())}`));
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2"><Globe className="size-4" /> Sending domain health</CardTitle>
        <CardDescription>Check SPF, DKIM and DMARC before you launch. Missing records are the most common cause of spam-folder placement.</CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="flex gap-2">
          <Input placeholder="mail.yourcompany.com" value={domain} onChange={(e) => setDomain(e.target.value)} onKeyDown={(e) => e.key === "Enter" && domain && check()} />
          <Button onClick={check} disabled={!domain.trim() || busy}>Check</Button>
        </div>
        {result && (
          <div className="space-y-2">
            {result.checks.map((c) => (
              <div key={c.record} className="rounded-lg border p-3 text-sm">
                <div className="flex items-center gap-2 font-medium">
                  {c.ok ? <CheckCircle2 className="size-4 text-emerald-600" /> : <XCircle className="size-4 text-destructive" />}
                  {c.record} <span className="font-normal text-muted-foreground">· {c.host}</span>
                </div>
                {c.found.length > 0 ? <p className="mt-1 font-mono text-xs break-all text-muted-foreground">{c.found.join(" | ")}</p> : null}
                {!c.ok && <p className="mt-1 text-xs text-muted-foreground">{c.guidance}</p>}
              </div>
            ))}
            <ul className="list-disc pl-5 text-xs text-muted-foreground">{result.advice.map((a) => <li key={a}>{a}</li>)}</ul>
          </div>
        )}
      </CardContent>
    </Card>
  );
}

export default function IntegrationsPage() {
  const { workspaceId, can } = useSession();
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["integrations", workspaceId], queryFn: () => api<{ integrations: Integration[]; platform: Platform[] }>("/integrations") });
  const [connecting, setConnecting] = useState<Integration | null>(null);

  async function act(provider: string, method: string, path = "") {
    try {
      const r = await api<{ status?: string; last_error?: string } | undefined>(`/integrations/${provider}${path}`, { method });
      qc.invalidateQueries({ queryKey: ["integrations", workspaceId] });
      if (path === "/test") {
        if (r?.status === "ok") toast.success("Connection OK");
        else toast.error("Connection failed", { description: r?.last_error ?? undefined });
      } else toast.success("Disconnected");
    } catch (e) {
      toast.error(errorMessage(e));
    }
  }

  return (
    <>
      <PageHeader title="Integrations" description="Connect your data, research and inbox providers. Credentials are encrypted and scoped to this workspace." />
      {q.isLoading ? <LoadingRows rows={6} /> : q.isError || !q.data ? <ErrorState error={q.error} retry={() => q.refetch()} /> : (
        <div className="space-y-8">
          <div className="grid gap-4 md:grid-cols-2">
            {q.data.integrations.map((i) => (
              <Card key={i.provider}>
                <CardHeader>
                  <div className="flex items-center justify-between gap-2">
                    <CardTitle className="flex items-center gap-2"><Plug className="size-4" /> {i.label}</CardTitle>
                    {i.connected ? <StatusBadge status={i.status ?? "unverified"} /> : i.platform_configured ? (
                      <Badge variant="outline" className="font-normal">Platform key</Badge>
                    ) : <Badge variant="outline" className="font-normal text-muted-foreground">Not connected</Badge>}
                  </div>
                  <CardDescription>{i.description}</CardDescription>
                </CardHeader>
                <CardContent className="space-y-3">
                  {i.last_error && <p className="rounded-md bg-destructive/5 p-2 text-xs text-destructive">{i.last_error}</p>}
                  {i.last_checked_at && <p className="text-xs text-muted-foreground">Last checked {timeAgo(i.last_checked_at)}</p>}
                  {!i.connected && i.platform_configured && <p className="text-xs text-muted-foreground">Using the platform&apos;s shared key. Connect your own to use your plan and quotas.</p>}
                  {can("admin") ? (
                    <div className="flex flex-wrap gap-2">
                      <Button size="sm" variant={i.connected ? "outline" : "default"} onClick={() => setConnecting(i)}>{i.connected ? "Update" : "Connect"}</Button>
                      {i.connected && <Button size="sm" variant="outline" onClick={() => act(i.provider, "POST", "/test")}><RefreshCw /> Test</Button>}
                      {i.connected && <Button size="sm" variant="ghost" onClick={() => act(i.provider, "DELETE")}>Disconnect</Button>}
                    </div>
                  ) : <p className="text-xs text-muted-foreground">Admins can manage integrations.</p>}
                </CardContent>
              </Card>
            ))}
          </div>

          <div>
            <h2 className="mb-1 text-lg font-semibold">Platform services</h2>
            <p className="mb-4 text-sm text-muted-foreground">Configured by your OutreachOS administrator through environment variables.</p>
            <Card className="py-1">
              <ul className="divide-y">
                {q.data.platform.map((p) => (
                  <li key={p.provider + p.kind} className="flex items-center gap-3 px-4 py-3 text-sm">
                    {p.configured ? <CheckCircle2 className="size-4 text-emerald-600" /> : <Circle className="size-4 text-muted-foreground" />}
                    <div className="flex-1">
                      <p className="font-medium">{p.label} <span className="font-normal text-muted-foreground">· {humanize(p.kind)}</span></p>
                      {p.mode && <p className="text-xs text-muted-foreground">{p.mode}</p>}
                    </div>
                    <code className="text-xs text-muted-foreground">{p.env}</code>
                  </li>
                ))}
              </ul>
            </Card>
          </div>
          <DomainChecker />
        </div>
      )}
      {connecting && <ConnectDialog item={connecting} onClose={() => setConnecting(null)} />}
    </>
  );
}
