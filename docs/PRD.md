# OutreachOS — Product Requirements Document

## 1. Summary

OutreachOS is an AI Sales Development Representative (AI SDR) for B2B companies. It turns a company's
website into an Ideal Customer Profile, finds matching companies and decision-makers through licensed
data providers, researches each prospect with cited evidence, scores fit, drafts personalised outreach
that a human approves, runs compliant email sequences, classifies replies, and tracks opportunities
through to revenue.

The product's defining principle is **evidence over invention**: every fact shown about a prospect has a
source and a timestamp, every AI judgement is labelled as an assessment, and nothing fabricated (a lead,
an email address, a company fact, a relationship) is ever presented as real.

## 2. Users

| Persona | Need |
|---|---|
| Founder / owner of a small B2B company | Pipeline without hiring an SDR; minimal setup |
| Sales lead at a 10–200 person company | Scale personalised outbound while keeping control of messaging |
| Agency running outbound for clients | Many isolated client workspaces under one billing account |

## 3. End-to-end user journey (must work in the shipped product)

1. Sign up → organisation and first workspace are created; 14-day Starter trial starts.
2. Enter website → **Business Intelligence Agent** crawls a bounded set of pages and extracts overview,
   value proposition, offerings, target industries, differentiators, customer pain points. User edits and approves.
3. **ICP Generation Agent** proposes one or more ICPs (industries, sizes, countries, titles, personas,
   pain points, buying signals). User edits and approves; multiple ICPs per workspace.
4. **Lead discovery** runs the approved ICP against a configured, licensed provider (Apollo adapter shipped;
   provider interface for more). Results are deduplicated by domain / email / provider id, with provenance.
5. **Company Research Agent** fetches the prospect's site (+ search API if configured) and produces an
   evidence-backed summary. Every signal carries a source URL and a quote that is mechanically verified to
   appear in the fetched text; unverifiable signals are discarded.
6. **Qualification** — deterministic, configurable weighted scoring (0–100) over ICP fit dimensions, plus a
   clearly-labelled AI assessment of buying signals. Output: score, status, reasoning, evidence, missing info.
7. **Email Personalization Agent** drafts a sequence (initial + follow-ups) per contact in a chosen style. Each
   personalised claim must reference a stored research signal; drafts that reference unknown evidence are rejected.
8. User reviews/edits/approves messages. The first campaign of a workspace requires explicit owner/admin
   approval and a complete compliance profile (sender identity, postal address, unsubscribe).
9. Scheduler sends within send windows and daily limits, honours suppression lists, adds RFC 8058 one-click
   unsubscribe, records delivery/bounce/complaint events from signed provider webhooks.
10. Replies arrive via IMAP polling or a signed inbound webhook; unsubscribe intent is detected deterministically
    and suppressed immediately; the **Reply Classification Agent** labels the rest and drafts a suggested response.
    Nothing is auto-sent unless the workspace has explicitly enabled it for that category and confidence.
11. Interested replies create opportunities in the pipeline (stages, meetings, value, notes, tasks).
12. Analytics show measured metrics (from events) separately from estimates.
13. Billing via Stripe Checkout + Customer Portal; usage limits enforced per plan.

## 4. Functional requirements by module

See the master brief; the implementation status of each requirement is tracked in `docs/STATUS.md`.

## 5. Non-functional requirements

- **Tenant isolation**: every tenant-owned row carries `workspace_id`; all access goes through a
  workspace-scoped dependency that verifies membership. Covered by isolation tests.
- **Security**: Argon2id passwords, short-lived JWT access tokens in httpOnly cookies, rotating refresh tokens
  stored hashed, rate limiting on auth, SSRF-safe fetching, encrypted integration secrets, verified webhooks.
- **AI safety**: external content (websites, emails, search results) is wrapped as untrusted data; outputs are
  schema-constrained and post-validated against evidence; LLMs are not used for deterministic work
  (scoring math, dedup, unsubscribe detection, scheduling).
- **Honesty of data**: demo/simulation data is generated only in `APP_ENV=development` (or when explicitly
  enabled), stored with `is_demo`/`simulated` flags, and badged in the UI. Demo contacts use the reserved
  `.example` TLD and can never be sent to through a real email transport.
- **Reliability**: idempotent sends (idempotency key + row locks), idempotent webhook processing, Celery
  retries with backoff, agent retries and timeouts, failure states visible in the UI.

## 6. Out of scope for v1

LinkedIn automation, phone dialing, a built-in calendar (meeting links are stored, not hosted),
multi-mailbox rotation, and open/click pixel tracking (opens are unreliable and privacy-hostile; we measure
delivery, bounces and replies).

## 7. Plans (defaults, configurable via `PLANS_JSON`)

| Plan | Price | Leads / mo | Research runs / mo | Emails / mo | Seats | Workspaces |
|---|---|---|---|---|---|---|
| Starter (14-day trial) | $49 | 250 | 250 | 1,000 | 2 | 1 |
| Growth | $199 | 2,500 | 2,500 | 10,000 | 5 | 3 |
| Agency | $599 | 10,000 | 10,000 | 50,000 | 20 | 25 |
