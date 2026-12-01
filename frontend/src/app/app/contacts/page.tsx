"use client";

import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronLeft, ChevronRight, FileSearch, Megaphone, Plus, Search, Users } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import { toast } from "sonner";

import { EnrollDialog, ResearchDialog } from "@/components/app/bulk-actions";
import {
  DemoBadge, EmailStatusBadge, EmptyState, ErrorState, Field, LoadingRows, NativeSelect, PageHeader, ScorePill, StatusBadge,
} from "@/components/app/common";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { api, errorMessage } from "@/lib/api";
import { LEAD_STATUSES } from "@/lib/constants";
import { timeAgo } from "@/lib/format";
import { useSession } from "@/lib/session";
import type { Contact, Paged } from "@/lib/types";


function AddContactDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (o: boolean) => void }) {
  const qc = useQueryClient();
  const [f, setF] = useState({ full_name: "", title: "", email: "", company_name: "", company_domain: "", linkedin_url: "", country: "" });
  const [busy, setBusy] = useState(false);
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement>) => setF({ ...f, [k]: e.target.value });

  async function save() {
    setBusy(true);
    try {
      const body = Object.fromEntries(Object.entries(f).map(([k, v]) => [k, v.trim() || null]));
      await api("/contacts", { method: "POST", body });
      qc.invalidateQueries({ queryKey: ["contacts"] });
      toast.success("Contact added");
      onOpenChange(false);
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Add contact</DialogTitle>
          <DialogDescription>Manually added emails are marked “unverified”. Only add people you have a lawful basis to contact.</DialogDescription>
        </DialogHeader>
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Full name"><Input value={f.full_name} onChange={set("full_name")} /></Field>
          <Field label="Title"><Input value={f.title} onChange={set("title")} /></Field>
          <Field label="Email"><Input type="email" value={f.email} onChange={set("email")} /></Field>
          <Field label="Country"><Input value={f.country} onChange={set("country")} /></Field>
          <Field label="Company name"><Input value={f.company_name} onChange={set("company_name")} /></Field>
          <Field label="Company domain"><Input placeholder="acme.com" value={f.company_domain} onChange={set("company_domain")} /></Field>
          <div className="sm:col-span-2"><Field label="LinkedIn URL"><Input value={f.linkedin_url} onChange={set("linkedin_url")} /></Field></div>
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>Cancel</Button>
          <Button onClick={save} disabled={busy || !f.full_name.trim()}>Add contact</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function ContactsInner() {
  const { workspaceId, can } = useSession();
  const router = useRouter();
  const params = useSearchParams();
  const [q, setQ] = useState(params.get("q") ?? "");
  const [debounced, setDebounced] = useState(q);
  const [status, setStatus] = useState(params.get("status") ?? "");
  const [minScore, setMinScore] = useState(params.get("min_score") ?? "");
  const [sort, setSort] = useState(params.get("sort") ?? "created");
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [dialog, setDialog] = useState<"research" | "enroll" | "add" | null>(null);
  const pageSize = 25;

  useEffect(() => {
    const t = setTimeout(() => { setDebounced(q); setPage(1); }, 300);
    return () => clearTimeout(t);
  }, [q]);

  const query = useQuery({
    queryKey: ["contacts", workspaceId, debounced, status, minScore, sort, page],
    queryFn: () => api<Paged<Contact>>("/contacts", { query: { q: debounced, status, min_score: minScore, sort, page, page_size: pageSize } }),
    placeholderData: keepPreviousData,
  });
  const items = query.data?.items ?? [];
  const total = query.data?.total ?? 0;
  const allSelected = items.length > 0 && items.every((c) => selected.has(c.id));
  const toggleAll = () => setSelected((s) => {
    const n = new Set(s);
    if (allSelected) items.forEach((c) => n.delete(c.id));
    else items.forEach((c) => n.add(c.id));
    return n;
  });
  const toggle = (id: string) => setSelected((s) => { const n = new Set(s); if (n.has(id)) n.delete(id); else n.add(id); return n; });
  const ids = [...selected];
  const filtered = !!(debounced || status || minScore);

  return (
    <>
      <PageHeader
        title="Contacts"
        description="People discovered from licensed providers or added by your team. Email status always reflects what the provider reported."
        actions={can("member") && <Button variant="outline" onClick={() => setDialog("add")}><Plus /> Add contact</Button>}
      />
      <div className="mb-4 flex flex-col gap-2 lg:flex-row lg:items-center">
        <div className="relative flex-1">
          <Search className="pointer-events-none absolute top-2 left-2.5 size-4 text-muted-foreground" />
          <Input className="pl-8" placeholder="Search name, email or title" value={q} onChange={(e) => setQ(e.target.value)} />
        </div>
        <div className="flex gap-2">
          <NativeSelect className="w-40" value={status} onChange={(e) => { setStatus(e.target.value); setPage(1); }} aria-label="Status">
            <option value="">All statuses</option>
            {LEAD_STATUSES.map((s) => <option key={s} value={s}>{s.replace("_", " ")}</option>)}
          </NativeSelect>
          <NativeSelect className="w-36" value={minScore} onChange={(e) => { setMinScore(e.target.value); setPage(1); }} aria-label="Minimum score">
            <option value="">Any score</option>
            <option value="70">Score ≥ 70</option>
            <option value="50">Score ≥ 50</option>
            <option value="30">Score ≥ 30</option>
          </NativeSelect>
          <NativeSelect className="w-36" value={sort} onChange={(e) => setSort(e.target.value)} aria-label="Sort">
            <option value="created">Newest first</option>
            <option value="score">Highest score</option>
          </NativeSelect>
        </div>
      </div>

      {selected.size > 0 && can("member") && (
        <div className="sticky top-16 z-20 mb-3 flex flex-wrap items-center gap-2 rounded-lg border bg-background/95 p-2 shadow-sm backdrop-blur">
          <span className="px-2 text-sm font-medium">{selected.size} selected</span>
          <Button size="sm" onClick={() => setDialog("research")}><FileSearch /> Research & qualify</Button>
          <Button size="sm" variant="outline" onClick={() => setDialog("enroll")}><Megaphone /> Add to campaign</Button>
          <Button size="sm" variant="ghost" onClick={() => setSelected(new Set())}>Clear</Button>
        </div>
      )}

      {query.isLoading ? <LoadingRows rows={8} /> : query.isError ? <ErrorState error={query.error} retry={() => query.refetch()} /> : !items.length ? (
        <EmptyState
          icon={Users}
          title={filtered ? "No contacts match your filters" : "No contacts yet"}
          description={filtered ? "Try clearing a filter." : "Discover leads from an approved ICP, or add a contact manually."}
          action={!filtered && <Button render={<Link href="/app/find-leads" />}>Find leads</Button>}
        />
      ) : (
        <Card className="py-0">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead className="w-8"><Checkbox checked={allSelected} onCheckedChange={toggleAll} aria-label="Select all" /></TableHead>
                <TableHead>Name</TableHead>
                <TableHead>Company</TableHead>
                <TableHead>Email</TableHead>
                <TableHead>Status</TableHead>
                <TableHead>Score</TableHead>
                <TableHead>Source</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {items.map((c) => (
                <TableRow key={c.id} className="cursor-pointer" onClick={() => router.push(`/app/contacts/${c.id}`)} data-state={selected.has(c.id) ? "selected" : undefined}>
                  <TableCell onClick={(e) => e.stopPropagation()}>
                    <Checkbox checked={selected.has(c.id)} onCheckedChange={() => toggle(c.id)} aria-label={`Select ${c.full_name}`} />
                  </TableCell>
                  <TableCell>
                    <div className="flex items-center gap-1.5 font-medium">{c.full_name}{c.is_demo && <DemoBadge />}</div>
                    <div className="max-w-56 truncate text-xs text-muted-foreground">{c.title ?? "—"}</div>
                  </TableCell>
                  <TableCell>
                    {c.company_id ? (
                      <Link href={`/app/companies/${c.company_id}`} onClick={(e) => e.stopPropagation()} className="hover:underline">{c.company_name}</Link>
                    ) : "—"}
                  </TableCell>
                  <TableCell>
                    <div className="max-w-52 truncate text-sm">{c.email ?? "—"}</div>
                    <EmailStatusBadge status={c.email_status} />
                  </TableCell>
                  <TableCell><StatusBadge status={c.status} /></TableCell>
                  <TableCell><ScorePill score={c.latest_score} /></TableCell>
                  <TableCell className="text-xs text-muted-foreground">{c.source_provider ?? "—"}<br />{timeAgo(c.created_at)}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
          <div className="flex items-center justify-between border-t px-4 py-2.5 text-sm text-muted-foreground">
            <span>{total} contact{total === 1 ? "" : "s"}</span>
            <div className="flex items-center gap-1">
              <Button size="icon-sm" variant="ghost" disabled={page <= 1} onClick={() => setPage(page - 1)} aria-label="Previous page"><ChevronLeft /></Button>
              <span className="tabular-nums">{page} / {Math.max(1, Math.ceil(total / pageSize))}</span>
              <Button size="icon-sm" variant="ghost" disabled={page * pageSize >= total} onClick={() => setPage(page + 1)} aria-label="Next page"><ChevronRight /></Button>
            </div>
          </div>
        </Card>
      )}

      {dialog === "research" && <ResearchDialog open onOpenChange={(o) => !o && setDialog(null)} contactIds={ids} />}
      {dialog === "enroll" && <EnrollDialog open onOpenChange={(o) => !o && setDialog(null)} contactIds={ids} />}
      {dialog === "add" && <AddContactDialog open onOpenChange={(o) => !o && setDialog(null)} />}
    </>
  );
}

export default function ContactsPage() {
  return (
    <Suspense>
      <ContactsInner />
    </Suspense>
  );
}
