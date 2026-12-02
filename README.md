# OutreachOS

An AI SDR workspace that helps a team go from "here's our website" to booked meetings, with a human in
the loop at every step that matters.

> **Status: not production-ready.** Everything below is implemented and covered by automated tests, but no
> provider integration has yet completed a successful live request, and CI has not yet run on GitHub. See
> [docs/STATUS.md](docs/STATUS.md) for what is verified and how.

1. **Understand the business.** Claude reads your website and drafts a business profile, which you edit and approve.
2. **Define who to sell to.** It generates ideal customer profiles, and you approve the ones to use.
3. **Find leads.** Leads come from a licensed data provider (Apollo). Leads are never invented, and guessed emails are never shown as verified or sent to.
4. **Research.** Each company is researched, and every signal carries a quote checked against the page or search result it came from.
5. **Score.** Each score is split into provider data, verified evidence and AI assessment.
6. **Write.** Emails are personalised and cite the evidence they use.
7. **Approve and send.** A person approves the first campaign. Each workspace sends only from its own sending domains, verified with the email provider (SPF/DKIM, DMARC guidance) and re-checked on the server before every send. Suppression lists, an unsubscribe in every email and daily limits are enforced.
8. **Handle replies.** Opt-outs are detected by rules; uncertain or sensitive replies go to a human and are never auto-sent.
9. **Track deals.** A pipeline, tasks, and analytics that keep measured numbers apart from estimates and simulated activity.
10. **Billing** through Stripe.

## Stack

| Layer | Tech |
|---|---|
| Web | Next.js 16 (App Router), React 19, TypeScript, Tailwind v4, shadcn/ui, TanStack Query, React Hook Form + Zod, Recharts |
| API | FastAPI, Pydantic v2, SQLAlchemy 2, Alembic |
| Agents | Claude (`claude-opus-5-5`) via the Anthropic SDK, orchestrated with LangGraph |
| Jobs | Celery + Redis (worker and beat) |
| Data | PostgreSQL (Neon in production) |
| Ops | Docker, OpenTelemetry, Sentry, Langfuse, structured logs |

## Quick start (local development)

Requires Python 3.12+, Node 20+ and Docker.

```bash
# 1. Postgres (localhost:5434) and Redis (localhost:6380)
docker compose up -d postgres redis

# 2. API
cd backend
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env            # works as-is for development
alembic upgrade head
uvicorn app.main:app --reload --port 8000

# 3. Worker and scheduler (new terminal, in backend/ with the venv active)
celery -A app.workers.celery_app worker -B --loglevel=INFO

# 4. Web (new terminal)
cd frontend
cp .env.example .env.local
npm install
npm run dev                     # http://localhost:3000
```

Without any provider keys the app still runs the whole journey in development. It uses an **AI simulator**,
**demo leads** on `.example` domains and a **dev email sink** that sends nothing. Each of these is badged in the
UI ("Simulated", "Demo") and kept out of measured analytics. Add keys to `backend/.env` to use real services
(see [docs/INTEGRATIONS.md](docs/INTEGRATIONS.md)).

In development, sending domains added under Settings → Workspace are verified instantly in simulation; with
Resend or SES they must pass real DNS verification first. Live domain verification has not yet been run against
either provider (see [docs/STATUS.md](docs/STATUS.md)).

### Everything in Docker

```bash
cp backend/.env.example backend/.env
docker compose --profile full up --build    # web :3000, api :8000
```

## Tests

```bash
# Backend: needs the compose Postgres and Redis running (includes migration validation)
cd backend && ruff check . && pytest

# Agent evals: simulator by default; with ANTHROPIC_API_KEY set they run against the live model (costs tokens)
python -m evals.run                    # all suites
python -m evals.run --suite replies --strict

# Frontend
cd frontend
npm run typecheck && npm run lint
npm test                               # Vitest unit and component tests
npm run build
npm run test:e2e                       # Playwright; needs API, worker and `npm start` running, plus Chrome
```

GitHub Actions (`.github/workflows/ci.yml`) runs the lint, test, migration, build and security checks on every pull
request; production deploys only happen after it passes (see [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) → CI/CD).

### Live integration checks

Automated tests mock every provider. To check a real provider, put **test** credentials in `backend/.env` and run:

```bash
cd backend
python -m app.live                 # free checks for every provider with credentials
python -m app.live --spend         # also checks that cost money or credits
python -m app.live domain --help   # sending-domain verification (Resend/SES), sends only to test inboxes
```

Results are written to `docs/live-results/` as evidence. Details in
[docs/INTEGRATIONS.md](docs/INTEGRATIONS.md) → Live integration testing.

## Repository layout

```
backend/
  app/api/routes/      HTTP endpoints (one module per area)
  app/agents/          LangGraph graphs, prompts, output schemas, run_agent()
  app/services/        Business logic (campaigns, inbox, scoring, billing, compliance…)
  app/integrations/    Apollo, search, email transports, IMAP
  app/models/          SQLAlchemy models
  app/workers/         Celery app and tasks
  app/live/            Live integration checks against real provider APIs (python -m app.live)
  alembic/             Migrations
  tests/               pytest, including tenant isolation
  evals/               Agent eval datasets and runner
frontend/
  src/app/             Landing, auth pages, /app/* product pages
  src/components/      UI kit (shadcn), app shell, feature components
  src/lib/             API client, session, types, formatting
  e2e/                 Playwright journey tests
deploy/aws/            Least-privilege IAM policy for SES
docs/                  Product and engineering docs; docs/live-results/ holds live-check evidence
.github/               CI, deploy and Dependabot configuration
```

## Documentation

| Doc | What's in it |
|---|---|
| [PRD](docs/PRD.md) | Product requirements, personas, journey, guardrails |
| [Architecture](docs/ARCHITECTURE.md) | Components, agents, request and job flows, security model |
| [Database](docs/DATABASE.md) | Tables, tenancy rules, data-honesty columns, migrations, data rights |
| [Deployment](docs/DEPLOYMENT.md) | Vercel + Railway + Neon + Redis, environment variables, webhooks, CI/CD, monitoring and alerting, release checklist |
| [Integrations](docs/INTEGRATIONS.md) | Getting and configuring each provider credential; running live integration checks |
| [Status](docs/STATUS.md) | Implemented / tested / live-tested / production-verified status for every integration, known limitations |
| [Audit](docs/AUDIT.md) | Pre-launch technical audit: feature status, production blockers, remediation plan |
