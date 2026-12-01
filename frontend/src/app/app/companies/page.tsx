"use client";

import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Building2, ChevronLeft, ChevronRight, FileSearch, Search } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { ResearchDialog } from "@/components/app/bulk-actions";
import { DemoBadge, EmptyState, ErrorState, LoadingRows, PageHeader } from "@/components/app/common";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { api } from "@/lib/api";
import { fmtNumber, timeAgo } from "@/lib/format";
import { useSession } from "@/lib/session";
import type { Company, Paged } from "@/lib/types";

export default function CompaniesPage() {
  const { workspaceId, can } = useSession();
  const router = useRouter();
  const [q, setQ] = useState("");
  const [debounced, setDebounced] = useState("");
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [research, setResearch] = useState(false);
  const pageSize = 25;

  useEffect(() => {
    const t = setTimeout(() => { setDebounced(q); setPage(1); }, 300);
    return () => clearTimeout(t);
  }, [q]);

  const query = useQuery({
    queryKey: ["companies", workspaceId, debounced, page],
    queryFn: () => api<Paged<Company>>("/companies", { query: { q: debounced, page, page_size: pageSize } }),
    placeholderData: keepPreviousData,
  });
  const items = query.data?.items ?? [];
  const total = query.data?.total ?? 0;
  const toggle = (id: string) => setSelected((s) => { const n = new Set(s); if (n.has(id)) n.delete(id); else n.add(id); return n; });

  return (
    <>
      <PageHeader title="Companies" description="Accounts discovered for your ICPs, with firmographics from your data provider and AI research status." />
      <div className="mb-4 flex flex-col gap-2 sm:flex-row sm:items-center">
        <div className="relative flex-1">
          <Search className="pointer-events-none absolute top-2 left-2.5 size-4 text-muted-foreground" />
          <Input className="pl-8" placeholder="Search name or domain" value={q} onChange={(e) => setQ(e.target.value)} />
        </div>
        {selected.size > 0 && can("member") && (
          <Button onClick={() => setResearch(true)}><FileSearch /> Research {selected.size} compan{selected.size === 1 ? "y" : "ies"}</Button>
        )}
      </div>
      {query.isLoading ? <LoadingRows rows={8} /> : query.isError ? <ErrorState error={query.error} retry={() => query.refetch()} /> : !items.length ? (
        <EmptyState icon={Building2} title={debounced ? "No companies match" : "No companies yet"}
          description={debounced ? undefined : "Companies are created when you discover leads or add contacts."}
          action={!debounced && <Button render={<Link href="/app/find-leads" />}>Find leads</Button>} />
      ) : (
        <Card className="py-0">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead className="w-8" />
                <TableHead>Company</TableHead>
                <TableHead>Industry</TableHead>
                <TableHead className="text-right">Employees</TableHead>
                <TableHead>Location</TableHead>
                <TableHead className="text-right">Contacts</TableHead>
                <TableHead>Researched</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {items.map((c) => (
                <TableRow key={c.id} className="cursor-pointer" onClick={() => router.push(`/app/companies/${c.id}`)}>
                  <TableCell onClick={(e) => e.stopPropagation()}>
                    <Checkbox checked={selected.has(c.id)} onCheckedChange={() => toggle(c.id)} aria-label={`Select ${c.name}`} />
                  </TableCell>
                  <TableCell>
                    <div className="flex items-center gap-1.5 font-medium">{c.name}{c.is_demo && <DemoBadge />}</div>
                    <div className="text-xs text-muted-foreground">{c.domain ?? "—"}</div>
                  </TableCell>
                  <TableCell className="max-w-48 truncate">{c.industry ?? "—"}</TableCell>
                  <TableCell className="text-right tabular-nums">{fmtNumber(c.employee_count)}</TableCell>
                  <TableCell>{[c.city, c.country].filter(Boolean).join(", ") || "—"}</TableCell>
                  <TableCell className="text-right tabular-nums">{c.contacts_count ?? 0}</TableCell>
                  <TableCell className="text-xs text-muted-foreground">{c.researched_at ? timeAgo(c.researched_at) : "Not yet"}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
          <div className="flex items-center justify-between border-t px-4 py-2.5 text-sm text-muted-foreground">
            <span>{total} compan{total === 1 ? "y" : "ies"}</span>
            <div className="flex items-center gap-1">
              <Button size="icon-sm" variant="ghost" disabled={page <= 1} onClick={() => setPage(page - 1)} aria-label="Previous page"><ChevronLeft /></Button>
              <span className="tabular-nums">{page} / {Math.max(1, Math.ceil(total / pageSize))}</span>
              <Button size="icon-sm" variant="ghost" disabled={page * pageSize >= total} onClick={() => setPage(page + 1)} aria-label="Next page"><ChevronRight /></Button>
            </div>
          </div>
        </Card>
      )}
      {research && <ResearchDialog open onOpenChange={setResearch} companyIds={[...selected]} />}
    </>
  );
}
