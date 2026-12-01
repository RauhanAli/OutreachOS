import { BadgeCheck, FileSearch, Quote, Sparkles } from "lucide-react";

/** Static, illustrative product preview for the landing page (clearly fictional sample data). */
export function HeroPreview() {
  return (
    <div className="relative mx-auto w-full max-w-5xl text-left">
      <div className="absolute -inset-x-10 -top-10 -bottom-6 -z-10 rounded-[2.5rem] bg-gradient-to-b from-primary/15 via-primary/5 to-transparent blur-2xl" />
      <div className="overflow-hidden rounded-2xl border bg-card shadow-2xl shadow-primary/10">
        <div className="flex items-center gap-1.5 border-b bg-muted/40 px-4 py-2.5">
          <span className="size-2.5 rounded-full bg-red-400/70" />
          <span className="size-2.5 rounded-full bg-amber-400/70" />
          <span className="size-2.5 rounded-full bg-emerald-400/70" />
          <span className="ml-3 text-xs text-muted-foreground">Campaign review · Illustrative sample</span>
        </div>
        <div className="grid gap-0 md:grid-cols-[1.1fr_1fr]">
          <div className="space-y-4 border-b p-5 md:border-r md:border-b-0">
            <div className="flex items-center justify-between">
              <div>
                <p className="text-sm font-medium">Jordan Ellis · Head of Operations</p>
                <p className="text-xs text-muted-foreground">Northwind Freight (sample company)</p>
              </div>
              <span className="rounded-full bg-emerald-500/10 px-2 py-0.5 text-xs font-medium text-emerald-700 dark:text-emerald-400">
                Score 82
              </span>
            </div>
            <div className="rounded-lg border bg-background p-4 text-sm leading-relaxed">
              <p className="font-medium">Subject: picking errors at the new Reno site</p>
              <p className="mt-3 text-muted-foreground">
                Hi Jordan — saw that Northwind <mark className="rounded bg-primary/15 px-0.5 text-foreground">opened a second fulfilment centre in Reno</mark>{" "}
                this spring. Teams scaling to a new site usually find mis-picks creep up before the process settles…
              </p>
            </div>
            <div className="flex flex-wrap gap-2">
              <span className="inline-flex items-center gap-1 rounded-md bg-primary px-2.5 py-1 text-xs font-medium text-primary-foreground">
                <BadgeCheck className="size-3.5" /> Approve
              </span>
              <span className="rounded-md border px-2.5 py-1 text-xs">Edit</span>
              <span className="rounded-md border px-2.5 py-1 text-xs">Reject</span>
            </div>
          </div>
          <div className="space-y-3 bg-muted/20 p-5">
            <p className="flex items-center gap-1.5 text-xs font-medium tracking-wide text-muted-foreground uppercase">
              <FileSearch className="size-3.5" /> Evidence for this email
            </p>
            <div className="rounded-lg border bg-background p-3">
              <p className="flex items-center gap-1.5 text-xs font-medium">
                <Quote className="size-3.5 text-primary" /> Verified quote
              </p>
              <p className="mt-1.5 text-xs text-muted-foreground italic">
                “Our new Reno fulfilment centre opened in April, doubling capacity for West Coast orders.”
              </p>
              <p className="mt-1.5 text-[11px] text-muted-foreground">northwind-freight.example/news</p>
            </div>
            <div className="rounded-lg border bg-background p-3">
              <p className="flex items-center gap-1.5 text-xs font-medium">
                <Sparkles className="size-3.5 text-primary" /> Why they qualify
              </p>
              <ul className="mt-1.5 space-y-1 text-xs text-muted-foreground">
                <li>Industry match · logistics <span className="text-[10px]">(provider data)</span></li>
                <li>Expansion signal · new site <span className="text-[10px]">(verified evidence)</span></li>
                <li>Title match · operations leader <span className="text-[10px]">(provider data)</span></li>
              </ul>
            </div>
            <p className="text-[11px] text-muted-foreground">Quotes are checked against the cited page. Unsupported claims are discarded.</p>
          </div>
        </div>
      </div>
    </div>
  );
}
