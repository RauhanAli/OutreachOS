"use client";

import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import { fmtDate } from "@/lib/format";

type Point = Record<string, string | number>;

function ChartTooltip({ active, payload, label, valueLabel }: {
  active?: boolean; payload?: { value: number }[]; label?: string; valueLabel: string;
}) {
  if (!active || !payload?.length) return null;
  return (
    <div className="rounded-md border bg-popover px-2.5 py-1.5 text-xs shadow-md">
      <p className="text-muted-foreground">{label && /^\d{4}-\d{2}-\d{2}$/.test(label) ? fmtDate(label) : label}</p>
      <p className="font-medium tabular-nums text-foreground">
        {payload[0].value} {valueLabel}
      </p>
    </div>
  );
}

/** Single-series bar chart (one measure, one axis). Use one per measure rather than mixing scales. */
export function BarSeries({
  data, x, y, valueLabel, color = "var(--chart-1)", height = 180, dateAxis = true,
}: {
  data: Point[]; x: string; y: string; valueLabel: string; color?: string; height?: number; dateAxis?: boolean;
}) {
  if (!data.some((d) => Number(d[y]) > 0))
    return (
      <div style={{ height }} className="flex items-center justify-center rounded-lg border border-dashed text-sm text-muted-foreground">
        No {valueLabel} recorded in this period
      </div>
    );
  return (
    <div style={{ height }} role="img" aria-label={`${valueLabel} chart`}>
      <ResponsiveContainer width="100%" height="100%">
        <BarChart data={data} margin={{ top: 8, right: 4, left: -16, bottom: 0 }} barCategoryGap={2}>
          <CartesianGrid vertical={false} stroke="var(--border)" strokeDasharray="0" />
          <XAxis
            dataKey={x}
            tickLine={false}
            axisLine={false}
            tick={{ fontSize: 11, fill: "var(--muted-foreground)" }}
            tickFormatter={dateAxis ? (v: string) => fmtDate(v, { month: "short", day: "numeric" }) : undefined}
            minTickGap={24}
          />
          <YAxis allowDecimals={false} tickLine={false} axisLine={false} tick={{ fontSize: 11, fill: "var(--muted-foreground)" }} width={40} />
          <Tooltip cursor={{ fill: "var(--muted)", opacity: 0.6 }} content={<ChartTooltip valueLabel={valueLabel} />} />
          <Bar dataKey={y} fill={color} radius={[4, 4, 0, 0]} maxBarSize={28} />
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}

/** Horizontal funnel-style bars for stage counts. */
export function HBarSeries({ data, valueLabel, color = "var(--chart-1)" }: {
  data: { label: string; value: number }[]; valueLabel: string; color?: string;
}) {
  return (
    <div style={{ height: Math.max(120, data.length * 34) }} role="img" aria-label={`${valueLabel} by stage`}>
      <ResponsiveContainer width="100%" height="100%">
        <BarChart data={data} layout="vertical" margin={{ top: 0, right: 24, left: 8, bottom: 0 }} barCategoryGap={6}>
          <XAxis type="number" hide allowDecimals={false} />
          <YAxis type="category" dataKey="label" tickLine={false} axisLine={false} width={130} tick={{ fontSize: 12, fill: "var(--muted-foreground)" }} />
          <Tooltip cursor={{ fill: "var(--muted)", opacity: 0.6 }} content={<ChartTooltip valueLabel={valueLabel} />} />
          <Bar dataKey="value" fill={color} radius={[0, 4, 4, 0]} maxBarSize={20} label={{ position: "right", fontSize: 12, fill: "var(--foreground)" }} />
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}
