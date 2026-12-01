# OutreachOS — Architecture

```
 Browser ──► Next.js (Vercel)  ── /api/* rewrite (same-origin cookies) ──► FastAPI (Railway)
                                                                              │
                         ┌────────────────────────────────────────────────────┼──────────────┐
                         ▼                                                    ▼              ▼
                  PostgreSQL (Neon)                                   Redis (queue,     Celery worker + beat
                  SQLAlchemy 2 + Alembic                              rate limits)      (agents, sending, inbox)
                                                                                             │
     External: Anthropic Claude · Apollo (leads) · Brave/Tavily (search) · Resend/SES (send) · IMAP · Stripe
```

## Backend layout (`backend/app`)

| Path | Responsibility |
|---|---|
| `core/` | settings, DB session, security (hashing, JWT, signed tokens, secret encryption), logging, rate limiting, observability |
| `models/` | SQLAlchemy models (one module per domain) |
| `api/routes/` | Request/response Pydantic models live next to the route that uses them |
| `api/` | FastAPI routers; `deps.py` holds auth + **workspace context** (the tenant boundary) |
| `services/` | Business logic, no HTTP: discovery, scoring, campaigns, sending, inbox, analytics, billing, usage |
| `agents/` | LLM client, prompts (versioned), agent definitions, LangGraph graphs, guards, eval runner |
| `integrations/` | Provider adapters: lead providers, search, website fetcher, email transports, inbox, Stripe |
| `workers/` | Celery app, task definitions, beat schedule |

### Tenant model
`Organization` (billing entity, subscription) → `Workspace` (data boundary) → all business data.
`Membership(user, organization, role)` grants access to an organization's workspaces. Each API request names
its workspace via `X-Workspace-Id`; `WorkspaceContext` verifies membership and role, and services only accept
a context, never a bare workspace id from the client. Roles: `owner > admin > member > viewer`.

### Agents
All agents go through one function, `run_agent` (`app/agents/llm.py`), which:
- calls Claude (`claude-opus-5-5`) via `client.beta.messages.create` with `output_config.format` = JSON schema
  derived from the agent's Pydantic output model, then validates with Pydantic;
- enables server-side refusal fallbacks;
- records an `AgentRun` (prompt version, model, tokens, cost, latency, status, simulated flag);
- applies retries (SDK retries + one schema-repair retry) and a per-agent timeout;
- reports traces to Langfuse when configured.

When `ANTHROPIC_API_KEY` is absent and `APP_ENV=development`, a **simulator** answers instead. Each agent defines
a deterministic `simulate()` that only restates the evidence it was given; runs are stored with `simulated=true` and
the UI badges them "Simulated". In production a missing key is a configuration error, not a silent fallback.

LangGraph orchestrates the multi-step flows:
- `business_graph`: `fetch_site` (SSRF-safe, retried) → `extract_profile` (schema-validated; profile lands in
  `ready` and waits for **human approval**).
- `prospect_graph`: `research_company` (gather sources → research agent → mechanical evidence verification) →
  `qualify_lead` (deterministic weighted score).
- `reply_graph`: `deterministic_guards` (unsubscribe phrases, auto-reply headers) → `stop_sequence` →
  `classify_reply` → `crm_effects` (suppression, opportunity, follow-up task) → `response_policy` (auto-send only
  for owner-allowed categories above a confidence threshold; everything else waits for a human).

Personalised drafting (campaign service) runs after enrollment and leaves every email in `pending_approval`.
Human checkpoints are persisted DB states (`ready`/`approved` profile, `draft`/`approved` ICP, `pending_approval`
message, `requires_review` reply), so they survive restarts and need no in-memory graph interrupt.

Deterministic work stays in code: scoring arithmetic, dedup, email normalisation, unsubscribe detection,
send-window math, suppression, limits.

### Prompt-injection defences
External text is sanitised, length-capped and wrapped in `<untrusted_content source="…">` blocks; system prompts
instruct the model to treat it as data. Outputs are schema-constrained, and evidence is verified in code:
quotes must be found in the fetched text, URLs must be among fetched sources, and personalised claims must cite a
stored signal id. Agents have no tools that act on the world; sending is always a separate, policy-gated step.

### Email pipeline
`draft → pending_approval → approved → scheduled → sending → sent → delivered | bounced | failed`.
Dispatch runs every minute under `SELECT … FOR UPDATE SKIP LOCKED`; each message has a unique idempotency key passed
to the provider. Guards before each send: campaign active, contact not suppressed / not replied, daily limit,
send window, transport allowed for the data (demo data → dev sink only). Every message gets a `List-Unsubscribe`
(mailto + https one-click) header and a footer with the sender's postal address.

### Security summary
Argon2id · JWT access (15 min) + rotating refresh (30 d, hashed, reuse revokes the family) in httpOnly SameSite=Lax
cookies; a non-secret `oos_session=1` marker cookie lets the Next.js proxy route signed-in users without seeing a
token (the API still authorises every request) · Redis rate
limits · Fernet-encrypted integration secrets · SSRF-safe fetcher (scheme/port allowlist, DNS → public IPs only,
re-checked on every redirect, size + time caps) · Svix (Resend), SNS signature (SES), Stripe signature and HMAC
(inbound) webhook verification · idempotent webhook processing · audit log for security-relevant actions.

### Frontend (`frontend/`)
Next.js 16 App Router + TypeScript, Tailwind v4, shadcn/ui (Base UI primitives), TanStack Query, React Hook Form +
Zod, Recharts. The browser only talks to its own origin: `next.config.ts` rewrites `/api/*` to the FastAPI service,
so auth cookies are first-party and no CORS is needed. `src/proxy.ts` (Next 16's renamed middleware) redirects
signed-out visitors away from `/app/*`. `src/lib/api.ts` adds `X-Workspace-Id`, retries once after a silent refresh
on 401, and maps the API's `{detail: {code, message}}` errors to `ApiError`. Long-running work returns a job id;
`useJob` polls `/jobs/{id}` and the UI shows progress. Demo, simulated, AI-generated and estimated data each carry
a visible badge (`components/app/common.tsx`).
