"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, ShieldOff, Trash2, UserPlus } from "lucide-react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { toast } from "sonner";

import { ErrorState, Field, LoadingRows, NativeSelect, PageHeader, StatusBadge } from "@/components/app/common";
import { SendingDomainsCard } from "@/components/app/sending-domains";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter,
  AlertDialogHeader, AlertDialogTitle, AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import { api, errorMessage, setWorkspaceId } from "@/lib/api";
import { fmtDate, fmtDateTime, humanize } from "@/lib/format";
import { PASSWORD_HINT, passwordProblem } from "@/lib/password";
import { useSession } from "@/lib/session";
import type { Role, WorkspaceSettings } from "@/lib/types";

const AUTO_CATEGORIES = ["out_of_office", "need_more_info", "follow_up_later", "interested", "meeting_requested"];
const WEIGHTS = { industry: 20, company_size: 15, geography: 10, title: 20, buying_signals: 20, research_confidence: 10, contactability: 5 };

function useSaveWorkspace() {
  const { refetchWorkspace, workspaceId } = useSession();
  const qc = useQueryClient();
  return async (body: Record<string, unknown>, msg = "Settings saved") => {
    try {
      await api("/workspace", { method: "PATCH", body });
      refetchWorkspace();
      qc.invalidateQueries({ queryKey: ["setup", workspaceId] });
      toast.success(msg);
      return true;
    } catch (e) {
      toast.error(errorMessage(e));
      return false;
    }
  };
}

function WorkspaceTab() {
  const { workspace, can } = useSession();
  const save = useSaveWorkspace();
  const s = workspace?.settings ?? {};
  const [f, setF] = useState({
    name: workspace?.name ?? "", sender_name: s.sender_name ?? "", sender_email: s.sender_email ?? "", reply_to: s.reply_to ?? "",
    company_legal_name: s.company_legal_name ?? "", postal_address: s.postal_address ?? "", daily_send_limit: s.daily_send_limit ?? 200,
    timezone: s.timezone ?? "UTC",
  });
  const ro = !can("admin");
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => setF({ ...f, [k]: e.target.value });

  return (
    <div className="grid max-w-4xl gap-6">
      <Card>
        <CardHeader><CardTitle>Workspace</CardTitle></CardHeader>
        <CardContent className="grid gap-4 sm:grid-cols-2">
          <Field label="Workspace name"><Input value={f.name} onChange={set("name")} disabled={ro} /></Field>
          <Field label="Default timezone"><Input value={f.timezone} onChange={set("timezone")} placeholder="America/New_York" disabled={ro} /></Field>
        </CardContent>
      </Card>
      <SendingDomainsCard />
      <Card>
        <CardHeader>
          <CardTitle>Sender identity & compliance</CardTitle>
          <CardDescription>Required before launch. The postal address and legal name appear in every email footer (CAN-SPAM, PECR and similar laws).</CardDescription>
        </CardHeader>
        <CardContent className="grid gap-4 sm:grid-cols-2">
          <Field label="Sender name"><Input value={f.sender_name} onChange={set("sender_name")} disabled={ro} /></Field>
          <Field label="Sender email" hint="Must be on one of this workspace's sending domains (above)."><Input type="email" value={f.sender_email} onChange={set("sender_email")} disabled={ro} /></Field>
          <Field label="Reply-to (optional)"><Input type="email" value={f.reply_to} onChange={set("reply_to")} disabled={ro} /></Field>
          <Field label="Company legal name"><Input value={f.company_legal_name} onChange={set("company_legal_name")} disabled={ro} /></Field>
          <div className="sm:col-span-2"><Field label="Postal address"><Textarea rows={2} value={f.postal_address} onChange={set("postal_address")} disabled={ro} /></Field></div>
          <Field label="Workspace daily send limit" hint="Hard cap across all campaigns. Start low on new domains.">
            <Input type="number" min={1} max={2000} value={f.daily_send_limit} onChange={(e) => setF({ ...f, daily_send_limit: Number(e.target.value) || 1 })} disabled={ro} />
          </Field>
        </CardContent>
      </Card>
      {!ro && (
        <div>
          <Button onClick={() => save({
            ...f, sender_email: f.sender_email || null, reply_to: f.reply_to || null,
          })}>Save settings</Button>
        </div>
      )}
    </div>
  );
}

function AutomationTab() {
  const { workspace, can } = useSession();
  const save = useSaveWorkspace();
  const s: WorkspaceSettings = workspace?.settings ?? {};
  const [cats, setCats] = useState<string[]>(s.auto_send_reply_categories ?? []);
  const [conf, setConf] = useState(s.auto_send_min_confidence ?? 0.9);
  const [threshold, setThreshold] = useState(s.qualification_threshold ?? 60);
  const [weights, setWeights] = useState<Record<string, number>>({ ...WEIGHTS, ...(s.scoring_weights ?? {}) });
  const ro = !can("admin");

  return (
    <div className="grid max-w-4xl gap-6">
      <Card>
        <CardHeader>
          <CardTitle>Reply automation</CardTitle>
          <CardDescription>
            By default every response waits for a human. You can allow automatic responses for specific categories when the classifier is confident.
            Unsubscribes are never answered (they are suppressed), and replies flagged as sensitive or uncertain always go to review.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="grid gap-2 sm:grid-cols-2">
            {AUTO_CATEGORIES.map((c) => (
              <label key={c} className="flex items-center gap-2 text-sm">
                <Checkbox checked={cats.includes(c)} disabled={ro} onCheckedChange={() => setCats(cats.includes(c) ? cats.filter((x) => x !== c) : [...cats, c])} />
                Auto-respond to “{humanize(c)}”
              </label>
            ))}
          </div>
          <Field label={`Minimum confidence: ${Math.round(conf * 100)}%`}>
            <input type="range" min={0.5} max={1} step={0.01} value={conf} onChange={(e) => setConf(Number(e.target.value))} disabled={ro} className="w-full max-w-sm accent-[var(--primary)]" />
          </Field>
          {!ro && <Button onClick={() => save({ auto_send_reply_categories: cats, auto_send_min_confidence: conf })}>Save automation</Button>}
        </CardContent>
      </Card>
      <Card>
        <CardHeader>
          <CardTitle>Lead scoring</CardTitle>
          <CardDescription>Weights are relative: scores are normalised to 0–100. Contacts at or above the threshold are marked qualified.</CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <Field label="Qualification threshold">
            <Input type="number" min={0} max={100} className="w-32" value={threshold} onChange={(e) => setThreshold(Number(e.target.value))} disabled={ro} />
          </Field>
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            {Object.keys(WEIGHTS).map((k) => (
              <Field key={k} label={humanize(k)}>
                <Input type="number" min={0} max={100} value={weights[k]} onChange={(e) => setWeights({ ...weights, [k]: Number(e.target.value) || 0 })} disabled={ro} />
              </Field>
            ))}
          </div>
          {!ro && (
            <div className="flex gap-2">
              <Button onClick={() => save({ qualification_threshold: threshold, scoring_weights: weights })}>Save scoring</Button>
              <Button variant="ghost" onClick={() => setWeights(WEIGHTS)}>Reset to defaults</Button>
            </div>
          )}
          <p className="text-xs text-muted-foreground">New weights apply to future scoring runs. Re-run research to rescore existing leads.</p>
        </CardContent>
      </Card>
    </div>
  );
}

function TeamTab() {
  const { workspaceId, session, can } = useSession();
  const q = useQuery({
    queryKey: ["members", workspaceId],
    queryFn: () => api<{ members: { id: string; user_id: string; email: string; full_name: string; role: Role; joined_at: string }[]; invitations: { id: string; email: string; role: Role; expires_at: string }[] }>("/workspace/members"),
  });
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<Role>("member");
  const [link, setLink] = useState<string | null>(null);

  async function call(path: string, method: string, body?: unknown, msg?: string) {
    try {
      const r = await api<{ dev_invite_link?: string } | undefined>(path, { method, body });
      if (r?.dev_invite_link) setLink(r.dev_invite_link);
      q.refetch();
      if (msg) toast.success(msg);
      return true;
    } catch (e) {
      toast.error(errorMessage(e));
      return false;
    }
  }

  if (q.isLoading) return <LoadingRows />;
  if (q.isError || !q.data) return <ErrorState error={q.error} retry={() => q.refetch()} />;
  return (
    <div className="grid max-w-4xl gap-6">
      {can("admin") && (
        <Card>
          <CardHeader><CardTitle>Invite a teammate</CardTitle><CardDescription>Members can run research and campaigns; admins also manage settings and integrations; viewers are read-only.</CardDescription></CardHeader>
          <CardContent className="space-y-3">
            <div className="flex flex-col gap-2 sm:flex-row">
              <Input type="email" placeholder="name@company.com" value={email} onChange={(e) => setEmail(e.target.value)} />
              <NativeSelect className="sm:w-36" value={role} onChange={(e) => setRole(e.target.value as Role)}>
                {(["viewer", "member", "admin"] as Role[]).map((r) => <option key={r} value={r}>{humanize(r)}</option>)}
              </NativeSelect>
              <Button disabled={!email} onClick={async () => { if (await call("/workspace/members/invite", "POST", { email, role }, "Invitation sent")) setEmail(""); }}>
                <UserPlus /> Invite
              </Button>
            </div>
            {link && (
              <p className="rounded-md border border-dashed p-3 text-xs text-muted-foreground">
                Development only — no email was sent. Share this link: <code className="break-all text-foreground">{link}</code>
              </p>
            )}
          </CardContent>
        </Card>
      )}
      <Card className="py-0">
        <Table>
          <TableHeader><TableRow><TableHead>Member</TableHead><TableHead>Role</TableHead><TableHead>Joined</TableHead><TableHead /></TableRow></TableHeader>
          <TableBody>
            {q.data.members.map((m) => (
              <TableRow key={m.id}>
                <TableCell><p className="font-medium">{m.full_name}{m.user_id === session.user.id && <span className="text-muted-foreground"> (you)</span>}</p><p className="text-xs text-muted-foreground">{m.email}</p></TableCell>
                <TableCell>
                  {can("admin") && m.user_id !== session.user.id ? (
                    <NativeSelect className="h-7 w-28 text-xs" value={m.role} onChange={(e) => call(`/workspace/members/${m.id}`, "PATCH", { role: e.target.value }, "Role updated")}>
                      {(["viewer", "member", "admin", "owner"] as Role[]).map((r) => <option key={r} value={r}>{humanize(r)}</option>)}
                    </NativeSelect>
                  ) : <StatusBadge status={m.role} />}
                </TableCell>
                <TableCell className="text-muted-foreground">{fmtDate(m.joined_at)}</TableCell>
                <TableCell className="text-right">
                  {(can("admin") || m.user_id === session.user.id) && m.role !== "owner" && (
                    <Button size="sm" variant="ghost" onClick={() => call(`/workspace/members/${m.id}`, "DELETE", undefined, m.user_id === session.user.id ? "You left the organization" : "Member removed")}>
                      {m.user_id === session.user.id ? "Leave" : "Remove"}
                    </Button>
                  )}
                </TableCell>
              </TableRow>
            ))}
            {q.data.invitations.map((i) => (
              <TableRow key={i.id}>
                <TableCell><p className="text-muted-foreground">{i.email}</p><p className="text-xs text-muted-foreground">Invited · expires {fmtDate(i.expires_at)}</p></TableCell>
                <TableCell><StatusBadge status={i.role} /></TableCell>
                <TableCell />
                <TableCell className="text-right">{can("admin") && <Button size="sm" variant="ghost" onClick={() => call(`/workspace/invitations/${i.id}`, "DELETE", undefined, "Invitation revoked")}>Revoke</Button>}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </Card>
    </div>
  );
}

function SuppressionTab() {
  const { workspaceId, can } = useSession();
  const [search, setSearch] = useState("");
  const [bulk, setBulk] = useState("");
  const q = useQuery({
    queryKey: ["suppressions", workspaceId, search],
    queryFn: () => api<{ id: string; email: string; reason: string; source: string | null; created_at: string }[]>("/suppressions", { query: { q: search } }),
  });
  async function add() {
    try {
      const emails = bulk.split(/[\s,;]+/).map((e) => e.trim()).filter(Boolean);
      const r = await api<{ added: number }>("/suppressions", { method: "POST", body: { emails } });
      toast.success(`${r.added} address${r.added === 1 ? "" : "es"} suppressed`);
      setBulk("");
      q.refetch();
    } catch (e) {
      toast.error(errorMessage(e));
    }
  }
  return (
    <div className="grid max-w-4xl gap-6">
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2"><ShieldOff className="size-4" /> Suppression list</CardTitle>
          <CardDescription>Addresses here are never emailed from this workspace. Unsubscribes, hard bounces and complaints are added automatically. Entries cannot be removed.</CardDescription>
        </CardHeader>
        {can("member") && (
          <CardContent className="space-y-2">
            <Textarea rows={3} placeholder="Paste emails to suppress (one per line or comma-separated)" value={bulk} onChange={(e) => setBulk(e.target.value)} />
            <Button size="sm" onClick={add} disabled={!bulk.trim()}>Add to suppression list</Button>
          </CardContent>
        )}
      </Card>
      <Input placeholder="Search suppressed addresses" value={search} onChange={(e) => setSearch(e.target.value)} />
      {q.isLoading ? <LoadingRows /> : (
        <Card className="py-0">
          <Table>
            <TableHeader><TableRow><TableHead>Email</TableHead><TableHead>Reason</TableHead><TableHead>Source</TableHead><TableHead>Added</TableHead></TableRow></TableHeader>
            <TableBody>
              {q.data?.map((s) => (
                <TableRow key={s.id}>
                  <TableCell className="font-medium">{s.email}</TableCell>
                  <TableCell><StatusBadge status={s.reason} /></TableCell>
                  <TableCell className="max-w-56 truncate text-xs text-muted-foreground">{s.source ?? "—"}</TableCell>
                  <TableCell className="text-muted-foreground">{fmtDate(s.created_at)}</TableCell>
                </TableRow>
              ))}
              {!q.data?.length && <TableRow><TableCell colSpan={4} className="py-6 text-center text-muted-foreground">No suppressed addresses.</TableCell></TableRow>}
            </TableBody>
          </Table>
        </Card>
      )}
    </div>
  );
}

function AuditTab() {
  const { workspaceId } = useSession();
  const q = useQuery({
    queryKey: ["audit", workspaceId],
    queryFn: () => api<{ id: string; action: string; actor: string | null; entity_type: string | null; meta: Record<string, unknown>; created_at: string }[]>("/workspace/audit-log", { query: { limit: 200 } }),
  });
  if (q.isLoading) return <LoadingRows />;
  if (q.isError) return <ErrorState error={q.error} />;
  return (
    <Card className="max-w-5xl py-0">
      <Table>
        <TableHeader><TableRow><TableHead>When</TableHead><TableHead>Actor</TableHead><TableHead>Action</TableHead><TableHead>Details</TableHead></TableRow></TableHeader>
        <TableBody>
          {q.data?.map((a) => (
            <TableRow key={a.id}>
              <TableCell className="text-xs whitespace-nowrap text-muted-foreground">{fmtDateTime(a.created_at)}</TableCell>
              <TableCell className="text-sm">{a.actor ?? "system"}</TableCell>
              <TableCell className="font-mono text-xs">{a.action}</TableCell>
              <TableCell className="max-w-md truncate font-mono text-xs text-muted-foreground">{a.meta && Object.keys(a.meta).length ? JSON.stringify(a.meta) : ""}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </Card>
  );
}

function DataTab() {
  const { workspace, can } = useSession();
  const [confirm, setConfirm] = useState("");
  async function exportData() {
    try {
      const data = await api("/workspace/export");
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = `outreachos-export-${new Date().toISOString().slice(0, 10)}.json`;
      a.click();
      URL.revokeObjectURL(a.href);
    } catch (e) {
      toast.error(errorMessage(e));
    }
  }
  async function deleteWorkspace() {
    try {
      await api("/workspace/delete", { method: "POST", body: { confirm_name: confirm } });
      setWorkspaceId(null);
      window.location.href = "/app";
    } catch (e) {
      toast.error(errorMessage(e));
    }
  }
  return (
    <div className="grid max-w-3xl gap-6">
      <Card>
        <CardHeader><CardTitle>Export data</CardTitle><CardDescription>Download everything in this workspace as JSON (companies, contacts, campaigns, messages, replies, pipeline). Secrets are excluded.</CardDescription></CardHeader>
        <CardContent><Button variant="outline" onClick={exportData} disabled={!can("admin")}><Download /> Export workspace</Button></CardContent>
      </Card>
      {can("owner") && (
        <Card className="ring-destructive/30">
          <CardHeader><CardTitle className="text-destructive">Delete workspace</CardTitle><CardDescription>Permanently deletes this workspace and all of its data. This cannot be undone.</CardDescription></CardHeader>
          <CardContent>
            <AlertDialog>
              <AlertDialogTrigger render={<Button variant="destructive" />}><Trash2 /> Delete workspace</AlertDialogTrigger>
              <AlertDialogContent>
                <AlertDialogHeader>
                  <AlertDialogTitle>Delete “{workspace?.name}”?</AlertDialogTitle>
                  <AlertDialogDescription>Type the workspace name to confirm.</AlertDialogDescription>
                </AlertDialogHeader>
                <Input value={confirm} onChange={(e) => setConfirm(e.target.value)} placeholder={workspace?.name} />
                <AlertDialogFooter>
                  <AlertDialogCancel>Cancel</AlertDialogCancel>
                  <AlertDialogAction variant="destructive" disabled={confirm !== workspace?.name} onClick={deleteWorkspace}>Delete permanently</AlertDialogAction>
                </AlertDialogFooter>
              </AlertDialogContent>
            </AlertDialog>
          </CardContent>
        </Card>
      )}
    </div>
  );
}

function AccountTab() {
  const { session } = useSession();
  const qc = useQueryClient();
  const [name, setName] = useState(session.user.full_name);
  const [pw, setPw] = useState({ current_password: "", new_password: "" });
  return (
    <div className="grid max-w-2xl gap-6">
      <Card>
        <CardHeader><CardTitle>Profile</CardTitle><CardDescription>{session.user.email}</CardDescription></CardHeader>
        <CardContent className="space-y-3">
          <Field label="Full name"><Input value={name} onChange={(e) => setName(e.target.value)} /></Field>
          <Button onClick={async () => {
            try { await api("/auth/me", { method: "PATCH", body: { full_name: name }, noWorkspace: true }); qc.invalidateQueries({ queryKey: ["me"] }); toast.success("Profile updated"); }
            catch (e) { toast.error(errorMessage(e)); }
          }} disabled={!name.trim()}>Save</Button>
        </CardContent>
      </Card>
      <Card>
        <CardHeader><CardTitle>Change password</CardTitle><CardDescription>Forgot your current password? Sign out and use “Forgot password”.</CardDescription></CardHeader>
        <CardContent className="space-y-3">
          <Field label="Current password"><Input type="password" autoComplete="current-password" value={pw.current_password} onChange={(e) => setPw({ ...pw, current_password: e.target.value })} /></Field>
          <Field label="New password" hint={PASSWORD_HINT}><Input type="password" autoComplete="new-password" value={pw.new_password} onChange={(e) => setPw({ ...pw, new_password: e.target.value })} /></Field>
          <Button disabled={!pw.current_password || !!passwordProblem(pw.new_password)} onClick={async () => {
            try { await api("/auth/change-password", { method: "POST", body: pw, noWorkspace: true }); setPw({ current_password: "", new_password: "" }); toast.success("Password changed"); }
            catch (e) { toast.error(errorMessage(e)); }
          }}>Change password</Button>
        </CardContent>
      </Card>
    </div>
  );
}

function SettingsInner() {
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const { can, workspace } = useSession();
  const tab = params.get("tab") ?? "workspace";
  // Remount the forms when the saved workspace changes so they start from the server's values.
  const wsKey = workspace ? JSON.stringify([workspace.id, workspace.name, workspace.settings]) : "loading";
  return (
    <>
      <PageHeader title="Settings" description="Workspace, compliance, automation, team and data controls." />
      <Tabs value={tab} onValueChange={(v) => router.replace(`${pathname}?tab=${v}`)}>
        <TabsList className="mb-6 flex-wrap">
          <TabsTrigger value="workspace">Workspace</TabsTrigger>
          <TabsTrigger value="automation">Automation & scoring</TabsTrigger>
          <TabsTrigger value="team">Team</TabsTrigger>
          <TabsTrigger value="suppression">Suppression</TabsTrigger>
          {can("admin") && <TabsTrigger value="audit">Audit log</TabsTrigger>}
          <TabsTrigger value="data">Data</TabsTrigger>
          <TabsTrigger value="account">Account</TabsTrigger>
        </TabsList>
        <TabsContent value="workspace"><WorkspaceTab key={wsKey} /></TabsContent>
        <TabsContent value="automation"><AutomationTab key={wsKey} /></TabsContent>
        <TabsContent value="team"><TeamTab /></TabsContent>
        <TabsContent value="suppression"><SuppressionTab /></TabsContent>
        {can("admin") && <TabsContent value="audit"><AuditTab /></TabsContent>}
        <TabsContent value="data"><DataTab /></TabsContent>
        <TabsContent value="account"><AccountTab /></TabsContent>
      </Tabs>
    </>
  );
}

export default function SettingsPage() {
  return (
    <Suspense>
      <SettingsInner />
    </Suspense>
  );
}
