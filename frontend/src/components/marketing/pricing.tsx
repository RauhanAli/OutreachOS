"use client";

import { useQuery } from "@tanstack/react-query";
import { Check } from "lucide-react";
import Link from "next/link";

import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { api } from "@/lib/api";
import { fmtNumber } from "@/lib/format";
import type { Plan } from "@/lib/types";
import { cn } from "@/lib/utils";

const LIMIT_LABELS: Record<string, [string, string]> = {
  leads_discovered: ["lead / month", "leads / month"],
  research_runs: ["research run / month", "research runs / month"],
  emails_sent: ["email / month", "emails / month"],
  seats: ["seat", "seats"],
  workspaces: ["workspace", "workspaces"],
};

export function Pricing() {
  const { data, isLoading, isError } = useQuery({
    queryKey: ["public-plans"],
    queryFn: () => api<Plan[]>("/public/plans", { noWorkspace: true }),
    staleTime: 5 * 60_000,
  });

  if (isLoading)
    return (
      <div className="grid gap-6 md:grid-cols-3">
        {[0, 1, 2].map((i) => (
          <Skeleton key={i} className="h-[420px] rounded-2xl" />
        ))}
      </div>
    );
  if (isError || !data?.length)
    return <p className="text-center text-sm text-muted-foreground">Pricing is temporarily unavailable. Please check back shortly.</p>;

  return (
    <div className="grid gap-6 md:grid-cols-3">
      {data.map((p, i) => {
        const featured = i === 1;
        return (
          <div
            key={p.key}
            className={cn(
              "relative flex flex-col rounded-2xl border bg-card p-6",
              featured && "border-primary shadow-xl shadow-primary/10 ring-1 ring-primary",
            )}
          >
            {featured && (
              <span className="absolute -top-3 left-6 rounded-full bg-primary px-3 py-0.5 text-xs font-medium text-primary-foreground">
                Most popular
              </span>
            )}
            <h3 className="text-lg font-semibold">{p.name}</h3>
            <p className="mt-1 text-sm text-muted-foreground">{p.description}</p>
            <p className="mt-5">
              <span className="text-4xl font-semibold tracking-tight">${p.price_monthly_usd}</span>
              <span className="text-sm text-muted-foreground"> / month</span>
            </p>
            <ul className="mt-6 space-y-2 text-sm">
              {Object.entries(p.limits).map(([k, v]) => (
                <li key={k} className="flex items-center gap-2">
                  <Check className="size-4 text-primary" />
                  <span>
                    <span className="font-medium tabular-nums">{fmtNumber(v)}</span> {LIMIT_LABELS[k]?.[v === 1 ? 0 : 1] ?? k}
                  </span>
                </li>
              ))}
              {p.features.map((f) => (
                <li key={f} className="flex items-center gap-2">
                  <Check className="size-4 text-primary" />
                  {f}
                </li>
              ))}
            </ul>
            <div className="mt-auto pt-6">
              <Button
                className="w-full"
                size="lg"
                variant={featured ? "default" : "outline"}
                render={<Link href={`/register?plan=${p.key}`} />}
              >
                Start free trial
              </Button>
            </div>
          </div>
        );
      })}
    </div>
  );
}
