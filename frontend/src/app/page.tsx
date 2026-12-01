import {
  ArrowRight,
  BadgeCheck,
  BarChart3,
  Building2,
  FileSearch,
  Globe,
  Inbox,
  KanbanSquare,
  Mail,
  Rocket,
  ShieldCheck,
  Sparkles,
  Target,
  Users,
} from "lucide-react";
import Link from "next/link";

import { Logo } from "@/components/logo";
import { HeroPreview } from "@/components/marketing/hero-preview";
import { Pricing } from "@/components/marketing/pricing";
import { ThemeToggle } from "@/components/theme-toggle";
import { Button } from "@/components/ui/button";

const FEATURES = [
  { icon: Globe, title: "Business intelligence", body: "Paste your website. OutreachOS reads it and drafts your positioning, offer and customer pains for you to edit and approve." },
  { icon: Target, title: "ICPs you sign off", body: "AI proposes ideal customer profiles with industries, sizes, titles and buying signals. Nothing runs until you approve one." },
  { icon: Users, title: "Licensed lead data", body: "Discover companies and contacts through licensed providers. Every field keeps its source. No scraped or invented emails." },
  { icon: FileSearch, title: "Research with receipts", body: "Each buying signal carries a quote and a link. Quotes that don't appear on the cited page are thrown out automatically." },
  { icon: Sparkles, title: "Explainable scoring", body: "Every lead score breaks down into criteria, each marked as provider data, verified evidence or AI assessment." },
  { icon: Mail, title: "Personalised sequences", body: "Emails cite the evidence they rely on. Quality checks flag length, placeholders and spammy patterns before you review." },
  { icon: Inbox, title: "Reply intelligence", body: "Replies are classified, opt-outs are honoured instantly, and anything uncertain or sensitive waits for a human." },
  { icon: KanbanSquare, title: "Built-in pipeline", body: "Interested replies become opportunities with notes, tasks and meetings, so nothing slips between tools." },
  { icon: BarChart3, title: "Honest analytics", body: "Measured numbers and estimates are labelled separately. Simulated test activity never pollutes your metrics." },
];

const STEPS = [
  { n: "01", title: "Teach it your business", body: "Analyse your site, refine the profile, approve it." },
  { n: "02", title: "Define who to reach", body: "Generate and approve ICPs, then discover matching leads." },
  { n: "03", title: "Research & qualify", body: "Agents gather evidence and score every lead against your ICP." },
  { n: "04", title: "Approve the outreach", body: "Review personalised drafts with their evidence side by side." },
  { n: "05", title: "Launch with guardrails", body: "Send windows, daily caps, suppression and unsubscribe built in." },
  { n: "06", title: "Work the replies", body: "Classified inbox, suggested responses and a pipeline for wins." },
];

const USE_CASES = [
  { icon: Rocket, title: "Founders", body: "Validate a market and book first meetings without hiring an SDR team on day one." },
  { icon: Building2, title: "B2B sales teams", body: "Give reps researched, qualified accounts and first drafts they actually want to send." },
  { icon: Users, title: "Agencies", body: "Run outbound for multiple clients in isolated workspaces with separate data and audit logs." },
];

const FAQ = [
  { q: "Where do the leads come from?", a: "From licensed data providers you connect (Apollo.io today). Every company and contact records which provider supplied each field and when. OutreachOS never fabricates contacts, and never presents a guessed email address as verified." },
  { q: "Will it send emails without me?", a: "No. Before a workspace's first campaign goes out, a person must approve the emails. Each campaign needs approved first-touch emails, a sender identity and a postal address before it can launch. Replies that are uncertain or sensitive are never answered automatically." },
  { q: "How do you stop the AI making things up?", a: "Research signals must quote the source they cite, and quotes are checked mechanically against the fetched page. Personalisation can only reference verified signals. Website content is treated as untrusted data, which protects against prompt injection." },
  { q: "What about compliance and deliverability?", a: "Every email includes a one-click unsubscribe header and a footer with your postal address. Opt-outs, bounces and complaints go straight onto a suppression list. Daily limits and send windows apply per campaign and per workspace, and a DNS checker validates SPF, DKIM and DMARC. You remain responsible for having a lawful basis to contact people." },
  { q: "Which email providers are supported?", a: "Sending through Resend or Amazon SES, with delivery, bounce and complaint webhooks. Replies arrive through IMAP polling or a signed inbound webhook." },
  { q: "Can I try it before connecting anything?", a: "Yes. Development workspaces can use a clearly labelled demo data set of fictional companies on reserved .example domains. Demo contacts can never be emailed through a real provider." },
];

export default function LandingPage() {
  return (
    <div className="flex min-h-screen flex-col">
      <header className="sticky top-0 z-40 border-b bg-background/80 backdrop-blur">
        <div className="mx-auto flex h-14 max-w-6xl items-center justify-between px-4 sm:px-6">
          <Logo />
          <nav className="hidden items-center gap-6 text-sm text-muted-foreground md:flex">
            <a href="#features" className="hover:text-foreground">Features</a>
            <a href="#how" className="hover:text-foreground">How it works</a>
            <a href="#use-cases" className="hover:text-foreground">Use cases</a>
            <a href="#pricing" className="hover:text-foreground">Pricing</a>
            <a href="#faq" className="hover:text-foreground">FAQ</a>
          </nav>
          <div className="flex items-center gap-1">
            <ThemeToggle />
            <Button variant="ghost" render={<Link href="/login" />}>Sign in</Button>
            <Button render={<Link href="/register" />}>Start free</Button>
          </div>
        </div>
      </header>

      <main className="flex-1">
        {/* Hero */}
        <section className="relative overflow-hidden">
          <div className="absolute inset-0 -z-10 bg-[radial-gradient(ellipse_at_top,color-mix(in_oklch,var(--primary)_14%,transparent),transparent_60%)]" />
          <div className="mx-auto max-w-6xl px-4 pt-20 pb-16 text-center sm:px-6 sm:pt-28">
            <span className="inline-flex items-center gap-2 rounded-full border bg-background/60 px-3 py-1 text-xs text-muted-foreground">
              <ShieldCheck className="size-3.5 text-primary" /> Evidence-backed outbound, with a human in the loop
            </span>
            <h1 className="mx-auto mt-6 max-w-4xl text-4xl font-semibold tracking-tight text-balance sm:text-6xl">
              The AI SDR that <span className="text-primary">shows its work</span>
            </h1>
            <p className="mx-auto mt-5 max-w-2xl text-lg text-pretty text-muted-foreground">
              OutreachOS learns your business, finds licensed leads, researches each account with cited evidence and
              writes outreach you approve before anything is sent.
            </p>
            <div className="mt-8 flex flex-col items-center justify-center gap-3 sm:flex-row">
              <Button size="lg" className="h-11 px-5 text-base" render={<Link href="/register" />}>
                Start your free trial <ArrowRight className="size-4" />
              </Button>
              <Button size="lg" variant="outline" className="h-11 px-5 text-base" render={<a href="#how" />}>
                See how it works
              </Button>
            </div>
            <p className="mt-3 text-xs text-muted-foreground">14-day trial · No credit card required</p>
            <div className="mt-16">
              <HeroPreview />
            </div>
          </div>
        </section>

        {/* Principles */}
        <section className="border-y bg-muted/30">
          <div className="mx-auto grid max-w-6xl gap-6 px-4 py-10 sm:grid-cols-3 sm:px-6">
            {[
              { icon: BadgeCheck, t: "No invented data", d: "Leads come from licensed providers, with provenance on every field." },
              { icon: FileSearch, t: "Claims cite sources", d: "Unverifiable research is discarded before it reaches an email." },
              { icon: ShieldCheck, t: "You stay in control", d: "Approvals, opt-outs and sending limits are enforced, not optional." },
            ].map((p) => (
              <div key={p.t} className="flex gap-3">
                <p.icon className="mt-0.5 size-5 shrink-0 text-primary" />
                <div>
                  <p className="font-medium">{p.t}</p>
                  <p className="text-sm text-muted-foreground">{p.d}</p>
                </div>
              </div>
            ))}
          </div>
        </section>

        {/* Features */}
        <section id="features" className="mx-auto max-w-6xl scroll-mt-20 px-4 py-24 sm:px-6">
          <div className="mx-auto max-w-2xl text-center">
            <p className="text-sm font-medium text-primary">Everything an SDR does</p>
            <h2 className="mt-2 text-3xl font-semibold tracking-tight sm:text-4xl">From website to booked meeting</h2>
            <p className="mt-4 text-muted-foreground">
              Seven specialised AI agents handle the repetitive work. You make the decisions that matter.
            </p>
          </div>
          <div className="mt-14 grid gap-px overflow-hidden rounded-2xl border bg-border sm:grid-cols-2 lg:grid-cols-3">
            {FEATURES.map((f) => (
              <div key={f.title} className="bg-card p-6">
                <div className="mb-4 inline-flex rounded-lg bg-primary/10 p-2">
                  <f.icon className="size-5 text-primary" />
                </div>
                <h3 className="font-semibold">{f.title}</h3>
                <p className="mt-2 text-sm leading-relaxed text-muted-foreground">{f.body}</p>
              </div>
            ))}
          </div>
        </section>

        {/* How it works */}
        <section id="how" className="scroll-mt-20 border-y bg-muted/30">
          <div className="mx-auto max-w-6xl px-4 py-24 sm:px-6">
            <div className="mx-auto max-w-2xl text-center">
              <p className="text-sm font-medium text-primary">How it works</p>
              <h2 className="mt-2 text-3xl font-semibold tracking-tight sm:text-4xl">Six steps, two approvals, zero guesswork</h2>
            </div>
            <ol className="mt-14 grid gap-6 sm:grid-cols-2 lg:grid-cols-3">
              {STEPS.map((s) => (
                <li key={s.n} className="rounded-2xl border bg-card p-6">
                  <span className="font-mono text-sm text-primary">{s.n}</span>
                  <h3 className="mt-3 font-semibold">{s.title}</h3>
                  <p className="mt-1.5 text-sm text-muted-foreground">{s.body}</p>
                </li>
              ))}
            </ol>
          </div>
        </section>

        {/* Use cases */}
        <section id="use-cases" className="mx-auto max-w-6xl scroll-mt-20 px-4 py-24 sm:px-6">
          <div className="mx-auto max-w-2xl text-center">
            <p className="text-sm font-medium text-primary">Use cases</p>
            <h2 className="mt-2 text-3xl font-semibold tracking-tight sm:text-4xl">Built for teams who sell to businesses</h2>
          </div>
          <div className="mt-14 grid gap-6 md:grid-cols-3">
            {USE_CASES.map((u) => (
              <div key={u.title} className="rounded-2xl border bg-gradient-to-b from-primary/5 to-transparent p-6">
                <u.icon className="size-6 text-primary" />
                <h3 className="mt-4 text-lg font-semibold">{u.title}</h3>
                <p className="mt-2 text-sm text-muted-foreground">{u.body}</p>
              </div>
            ))}
          </div>
        </section>

        {/* Pricing */}
        <section id="pricing" className="scroll-mt-20 border-y bg-muted/30">
          <div className="mx-auto max-w-6xl px-4 py-24 sm:px-6">
            <div className="mx-auto mb-14 max-w-2xl text-center">
              <p className="text-sm font-medium text-primary">Pricing</p>
              <h2 className="mt-2 text-3xl font-semibold tracking-tight sm:text-4xl">Simple plans that grow with you</h2>
              <p className="mt-4 text-muted-foreground">Every plan starts with a 14-day free trial. Lead data provider fees are billed by your provider.</p>
            </div>
            <Pricing />
          </div>
        </section>

        {/* FAQ */}
        <section id="faq" className="mx-auto max-w-3xl scroll-mt-20 px-4 py-24 sm:px-6">
          <h2 className="text-center text-3xl font-semibold tracking-tight sm:text-4xl">Frequently asked questions</h2>
          <div className="mt-12 divide-y rounded-2xl border">
            {FAQ.map((f) => (
              <details key={f.q} className="group p-5 [&_summary::-webkit-details-marker]:hidden">
                <summary className="flex cursor-pointer list-none items-center justify-between gap-4 font-medium">
                  {f.q}
                  <span className="text-xl leading-none text-muted-foreground transition-transform group-open:rotate-45">+</span>
                </summary>
                <p className="mt-3 text-sm leading-relaxed text-muted-foreground">{f.a}</p>
              </details>
            ))}
          </div>
        </section>

        {/* CTA */}
        <section className="px-4 pb-24 sm:px-6">
          <div className="relative mx-auto max-w-5xl overflow-hidden rounded-3xl bg-primary px-6 py-16 text-center text-primary-foreground">
            <div className="absolute inset-0 bg-[radial-gradient(circle_at_30%_0%,rgb(255_255_255/0.18),transparent_50%)]" />
            <h2 className="relative text-3xl font-semibold tracking-tight sm:text-4xl">Put your outbound on autopilot, not on faith</h2>
            <p className="relative mx-auto mt-4 max-w-xl opacity-85">
              Set up your business profile in minutes and review your first researched leads today.
            </p>
            <Button size="lg" variant="secondary" className="relative mt-8 h-11 px-5 text-base" render={<Link href="/register" />}>
              Get started free <ArrowRight className="size-4" />
            </Button>
          </div>
        </section>
      </main>

      <footer className="border-t">
        <div className="mx-auto flex max-w-6xl flex-col items-center justify-between gap-4 px-4 py-8 text-sm text-muted-foreground sm:flex-row sm:px-6">
          <Logo />
          <p>© {new Date().getFullYear()} OutreachOS. All rights reserved.</p>
          <div className="flex gap-4">
            <a href="#pricing" className="hover:text-foreground">Pricing</a>
            <a href="#faq" className="hover:text-foreground">FAQ</a>
            <Link href="/login" className="hover:text-foreground">Sign in</Link>
          </div>
        </div>
      </footer>
    </div>
  );
}
