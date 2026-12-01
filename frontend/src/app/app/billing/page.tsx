"use client";

import { useQuery } from "@tanstack/react-query";
import { Check, ExternalLink } from "lucide-react";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import { toast } from "sonner";

import { ErrorState, LoadingRows, PageHeader, StatusBadge } from "@/components/app/common";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Progress } from "@/components/ui/progress";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { api, errorMessage } from "@/lib/api";
import { fmtDate, fmtMoney, fmtNumber, humanize } from "@/lib/format";
import { useSession } from "@/lib/session";
import type { Plan } from "@/lib/types";
import { cn } from "@/lib/utils";

interface BillingOverview {
  plan: string;
  subscription: { status: string | null; trial_ends_at: string | null; current_period_end: string | null; cancel_at_period_end: boolean; has_payment_method: boolean };
  usage: { metric: string; used: number; limit: number }[];
  period: string;
  plans: (Plan & { purchasable: boolean })[];
  invoices: { id: string; number: string | null; status: string; amount_due_cents: number; amount_paid_cents: number; currency: string; hosted_invoice_url: string | null; invoice_pdf: string | null; created_at: string }[];
  stripe_configured: boolean;
  can_manage: boolean;
}

function BillingInner() {
  const { workspaceId } = useSession();
  const params = useSearchParams();
  const q = useQuery({ queryKey: ["billing", workspaceId], queryFn: () => api<BillingOverview>("/billing") });
  const [busy, setBusy] = useState<string | null>(null);

  useEffect(() => {
    const c = params.get("checkout");
    if (c === "success") toast.success("Thanks! Your subscription is being activated.");
    if (c === "cancelled") toast.info("Checkout cancelled.");
  }, [params]);

  async function go(path: string, body: unknown, key: string) {
    setBusy(key);
    try {
      const r = await api<{ url: string }>(path, { method: "POST", body });
      window.location.href = r.url;
    } catch (e) {
      toast.error(errorMessage(e));
      setBusy(null);
    }
  }

  if (q.isLoading) return <LoadingRows rows={8} />;
  if (q.isError || !q.data) return <ErrorState error={q.error} retry={() => q.refetch()} />;
  const b = q.data;
  const sub = b.subscription;

  return (
    <>
      <PageHeader
        title="Billing"
        description="Your plan, usage this period and invoices. Billing is per organization and shared across its workspaces."
        actions={b.can_manage && sub.has_payment_method && b.stripe_configured && (
          <Button variant="outline" onClick={() => go("/billing/portal", {}, "portal")} disabled={!!busy}><ExternalLink /> Manage in Stripe</Button>
        )}
      />
      {!b.stripe_configured && (
        <Alert className="mb-6">
          <AlertTitle>Payments not configured</AlertTitle>
          <AlertDescription>Stripe keys are not set on this deployment, so plans cannot be purchased. Usage limits still apply.</AlertDescription>
        </Alert>
      )}
      <div className="grid gap-6 lg:grid-cols-[1fr_1fr]">
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2">{humanize(b.plan)} plan <StatusBadge status={sub.status ?? "none"} /><span className="ml-auto text-xs font-normal text-muted-foreground">Usage for {b.period}</span></CardTitle>
            <CardDescription>
              {sub.status === "trialing" && sub.trial_ends_at ? `Trial ends ${fmtDate(sub.trial_ends_at)}.` : null}
              {sub.current_period_end ? ` Renews ${fmtDate(sub.current_period_end)}.` : null}
              {sub.cancel_at_period_end ? " Cancels at period end." : null}
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            {b.usage.map((u) => {
              const pct = u.limit ? Math.min(100, (100 * u.used) / u.limit) : 0;
              return (
                <div key={u.metric}>
                  <div className="flex justify-between text-sm">
                    <span>{humanize(u.metric)}</span>
                    <span className={cn("tabular-nums", pct >= 90 && "font-medium text-destructive")}>{fmtNumber(u.used)} / {fmtNumber(u.limit)}</span>
                  </div>
                  <Progress value={pct} className="mt-1.5" />
                </div>
              );
            })}
          </CardContent>
        </Card>
        <Card className="pb-0">
          <CardHeader><CardTitle>Invoices</CardTitle></CardHeader>
          {b.invoices.length ? (
            <Table>
              <TableHeader><TableRow><TableHead>Date</TableHead><TableHead>Number</TableHead><TableHead>Status</TableHead><TableHead className="text-right">Amount</TableHead><TableHead /></TableRow></TableHeader>
              <TableBody>
                {b.invoices.map((i) => (
                  <TableRow key={i.id}>
                    <TableCell>{fmtDate(i.created_at)}</TableCell>
                    <TableCell className="text-muted-foreground">{i.number ?? "—"}</TableCell>
                    <TableCell><StatusBadge status={i.status} /></TableCell>
                    <TableCell className="text-right tabular-nums">{fmtMoney(i.amount_due_cents, i.currency.toUpperCase())}</TableCell>
                    <TableCell>{i.hosted_invoice_url && <a href={i.hosted_invoice_url} target="_blank" rel="noreferrer noopener" className="text-xs underline">View</a>}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          ) : <CardContent className="pb-4 text-sm text-muted-foreground">No invoices yet.</CardContent>}
        </Card>
      </div>

      <h2 className="mt-10 mb-4 text-lg font-semibold">Plans</h2>
      <div className="grid gap-4 md:grid-cols-3">
        {b.plans.map((p) => {
          const current = p.key === b.plan;
          return (
            <Card key={p.key} className={current ? "ring-2 ring-primary" : undefined}>
              <CardHeader>
                <CardTitle>{p.name}</CardTitle>
                <CardDescription>{p.description}</CardDescription>
              </CardHeader>
              <CardContent className="space-y-4">
                <p><span className="text-3xl font-semibold">${p.price_monthly_usd}</span><span className="text-sm text-muted-foreground"> / month</span></p>
                <ul className="space-y-1.5 text-sm">
                  {Object.entries(p.limits).map(([k, v]) => <li key={k} className="flex gap-2"><Check className="size-4 text-primary" />{fmtNumber(v)} {humanize(k).toLowerCase()}</li>)}
                  {p.features.map((f) => <li key={f} className="flex gap-2"><Check className="size-4 text-primary" />{f}</li>)}
                </ul>
                {current && sub.status === "active" ? (
                  <Button className="w-full" variant="outline" disabled>Current plan</Button>
                ) : (
                  <Button className="w-full" variant={current ? "default" : "outline"} disabled={!b.can_manage || !p.purchasable || !!busy}
                    onClick={() => go("/billing/checkout", { plan: p.key }, p.key)}>
                    {busy === p.key ? "Redirecting…" : current ? "Subscribe" : sub.has_payment_method ? "Switch plan" : "Choose plan"}
                  </Button>
                )}
                {!b.can_manage && <p className="text-xs text-muted-foreground">Only the organization owner can change plans.</p>}
              </CardContent>
            </Card>
          );
        })}
      </div>
    </>
  );
}

export default function BillingPage() {
  return (
    <Suspense>
      <BillingInner />
    </Suspense>
  );
}
