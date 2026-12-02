# OutreachOS — Deployment

Target topology:

| Component | Service | Notes |
|---|---|---|
| Web (Next.js) | **Vercel** | Proxies `/api/*` to the API so cookies stay first-party |
| API (FastAPI) | **Railway** service #1 | Image from `backend/Dockerfile` |
| Worker + scheduler (Celery) | **Railway** service #2 | Same image, different start command |
| Postgres | **Neon** | Pooled connection string |
| Redis | **Railway Redis** (or Upstash / Redis Cloud) | Celery broker + rate limits |

Local development uses `docker-compose.yml` instead (see the README).

---

## 1. Postgres (Neon)

1. Create a project and database.
2. Copy the **pooled** connection string and change the scheme to psycopg 3:
   `postgresql+psycopg://USER:PASSWORD@HOST/DB?sslmode=require`
3. Use it as `DATABASE_URL` for both the API and the worker.

## 2. Redis

Provision Redis and copy its URL (`redis://…` or `rediss://…` for TLS) into `REDIS_URL` for both the API and the worker.
If Redis is unreachable, rate limiting fails open (requests are allowed and a warning is logged), but background
jobs and sending stop. Treat Redis as required.

## 3. API on Railway

1. New service → deploy from the repo, **root directory `backend`**. Railway builds `backend/Dockerfile`.
2. The default start command runs `alembic upgrade head`, then uvicorn on `$PORT`.
   - With more than one API replica, move the migration into a pre-deploy command (`alembic upgrade head`) and
     set the start command to `uvicorn app.main:app --host 0.0.0.0 --port $PORT`.
3. Health check path: `/readyz` (checks Postgres and Redis). `/healthz` is a liveness probe with no dependencies.
4. Generate a public domain, e.g. `https://api.yourdomain.com`.
5. Set the environment variables in the table below.
6. Settings → **Wait for CI**: on. Railway then skips any commit whose GitHub checks failed (see CI/CD below).

## 4. Worker on Railway

1. Second service from the same repo and root (`backend`).
2. Start command:
   ```
   celery -A app.workers.celery_app worker -B --loglevel=INFO --concurrency=4
   ```
   `-B` embeds the beat scheduler: dispatch due emails every 60 s, poll IMAP inboxes every 120 s, and reconcile
   stuck jobs or messages every 600 s. **Run exactly one process with `-B`.** To scale out, add more workers
   *without* `-B`, or run a separate beat service (`celery -A app.workers.celery_app beat`) plus N workers.
3. No public domain or health check port. Use the same environment variables as the API.
4. Settings → **Wait for CI**: on, as for the API.
5. The worker has no HTTP port, so its health is watched from the API: point an external uptime monitor at
   `https://api.yourdomain.com/healthz/worker` (see Monitoring and alerting).

## 5. Web on Vercel

1. Import the repo, **root directory `frontend`**. Vercel detects Next.js.
2. Set `BACKEND_URL=https://api.yourdomain.com`.
   **This is read at build time.** Next.js bakes `rewrites()` into the build, so redeploy the web app after
   changing it.
3. Add your domain, e.g. `https://app.yourdomain.com`.
4. Production deploys come from GitHub Actions, not from Vercel's git integration: `frontend/vercel.json` turns off
   git deploys for `main` (PR preview deploys still happen). Add the repo secrets `VERCEL_TOKEN`, `VERCEL_ORG_ID`
   and `VERCEL_PROJECT_ID` (from `vercel link` → `.vercel/project.json`). **Until they are set, merges to `main`
   do not update the production web app** (the deploy job fails loudly instead).

Because the browser only calls its own origin (`/api/*` → rewrite → API), cookies are set on the web domain and
CORS is not involved for browser traffic. `CORS_ORIGINS` only matters for tools that call the API directly.

### Self-hosting the web app instead
`frontend/Dockerfile` builds a standalone Next.js image:
```bash
docker build --build-arg BACKEND_URL=https://api.yourdomain.com -t outreachos-web ./frontend
docker run -p 3000:3000 outreachos-web
```

---

## Environment variables (API and worker)

### Required in production
With `APP_ENV=production` the app **refuses to start** if `SECRET_KEY` is still the dev default, if
`ENCRYPTION_KEY` is empty, or if `EMAIL_TRANSPORT=dev_sink`. It also forces `COOKIE_SECURE` on. The other rows
are not checked at startup, but the product does not work correctly without them.

| Variable | Value |
|---|---|
| `APP_ENV` | `production` |
| `SECRET_KEY` | 64+ random characters (`python -c "import secrets;print(secrets.token_urlsafe(64))"`) |
| `ENCRYPTION_KEY` | Fernet key for integration secrets (`python -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())"`). **Back it up**: losing it makes stored integration credentials unreadable. |
| `DATABASE_URL`, `REDIS_URL` | See above |
| `APP_BASE_URL` | Public web URL, e.g. `https://app.yourdomain.com` (password-reset, invite and billing links) |
| `API_BASE_URL` | Public URL where `/api/v1/public/unsubscribe/*` is reachable. Either the API domain or the web domain (the web proxies `/api`). |
| `EMAIL_TRANSPORT` | `resend` or `ses` (`dev_sink` is refused in production) |
| `ANTHROPIC_API_KEY` | Required. Without it, and with `ALLOW_SIMULATED_AI` off (the default outside development), AI features report "unconfigured" and fail. They never silently fall back to the simulator. |
| `TRUSTED_PROXY_COUNT` | Proxies that append to `X-Forwarded-For` in front of the API. Vercel → Railway is typically `2`. Used for per-IP rate limits; see the note below. |

`COOKIE_SECURE` is forced on in production. Leave `COOKIE_DOMAIN` empty, since cookies belong to the web origin.

### Feature credentials
See [INTEGRATIONS.md](INTEGRATIONS.md) for how to obtain each one.

| Area | Variables |
|---|---|
| AI | `ANTHROPIC_API_KEY`, `ANTHROPIC_MODEL` (default `claude-opus-5-5`), `ANTHROPIC_EFFORT` (default `medium`) |
| Leads / research (platform defaults; workspaces can add their own) | `APOLLO_API_KEY`, `BRAVE_SEARCH_API_KEY`, `TAVILY_API_KEY` |
| Resend | `RESEND_API_KEY` (full access: it manages tenants' domains), `RESEND_WEBHOOK_SECRET`, optional `RESEND_DOMAIN_REGION` |
| SES | `AWS_REGION`, `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` (standard AWS chain; IAM permissions in INTEGRATIONS.md), `SES_CONFIGURATION_SET`, `SES_SNS_TOPIC_ARN` (required: only this topic's notifications are accepted) |
| Inbound email webhook | `INBOUND_WEBHOOK_SECRET` |
| Platform sending domain | `MESSAGE_ID_DOMAIN` (the platform's own domain for system mail; reserved from tenants), optional `RESERVED_SENDING_DOMAINS` |
| Stripe | `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`, `STRIPE_PRICE_STARTER`, `STRIPE_PRICE_GROWTH`, `STRIPE_PRICE_AGENCY`, optional `PLANS_JSON`, `TRIAL_DAYS` |
| Observability | `SENTRY_DSN`, `SENTRY_TRACES_SAMPLE_RATE`, `OTEL_EXPORTER_OTLP_ENDPOINT`, `OTEL_SERVICE_NAME`, `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_HOST`, `LOG_LEVEL`, `LOG_JSON=true` |
| Alerting | `ALERT_WEBHOOK_URL`, `ALERT_COOLDOWN_MINUTES`, `ALERT_*` thresholds (table in Monitoring and alerting), `WORKER_HEARTBEAT_MAX_AGE_SECONDS` |
| Safety switches | `ALLOW_DEMO_DATA` and `ALLOW_SIMULATED_AI` default to `false` outside development. Keep them off in production. |

**Setting `TRUSTED_PROXY_COUNT`.** The API reads the client IP that many entries from the *right* of
`X-Forwarded-For`, because the leftmost entries are client-controlled. To confirm the value, temporarily log the
`X-Forwarded-For` header on a request from a known IP and count the entries after it. If it is set too high,
all users share one rate-limit bucket. If too low, the limit applies to your proxy's IP. A wrong value never lets
a client choose its own key.

## Webhooks to register

| Provider | URL | Events |
|---|---|---|
| Stripe | `https://api.yourdomain.com/api/v1/webhooks/stripe` | `checkout.session.completed`, `customer.subscription.created/updated/deleted`, `invoice.paid`, `invoice.payment_failed`, `invoice.finalized` |
| Resend | `https://api.yourdomain.com/api/v1/webhooks/resend` | `email.delivered`, `email.bounced`, `email.complained`, `email.failed` |
| SES (via SNS HTTPS subscription) | `https://api.yourdomain.com/api/v1/webhooks/ses` | Delivery, Bounce, Complaint, Reject on your configuration set. The endpoint confirms the subscription automatically after checking the topic matches `SES_SNS_TOPIC_ARN` and verifying the SNS signature. |
| Inbound email (optional, alternative to IMAP) | `https://api.yourdomain.com/api/v1/webhooks/inbound-email` | Signed POST; see INTEGRATIONS.md |

Every webhook verifies its signature before acting. Delivery and billing events are deduplicated on the
provider's event id (`webhook_events`); inbound replies are deduplicated on their Message-ID.

## CI/CD

Workflows live in `.github/workflows/`.

**`ci.yml`** runs on every pull request and every push to `main`:

| Job | What it checks |
|---|---|
| Backend lint | `ruff check` (includes the flake8-bandit security rules) |
| Backend tests | `pytest` against Postgres 16 and Redis 7 service containers; every provider mocked; coverage report |
| Database migrations | single Alembic head; a fresh `upgrade head` produces exactly the schema the models declare (autogenerate diff must be empty); full `downgrade base` and re-upgrade; the deploy's own `alembic upgrade head`; offline SQL render |
| Frontend | `tsc --noEmit`, ESLint (max 20 warnings), Vitest, `next build` |
| Production images | both Dockerfiles build; the API image refuses to start with `APP_ENV=production` and no secrets |
| Security | `pip-audit` (Python deps), `npm audit --omit=dev --audit-level=high`, gitleaks secret scan of the history |
| `ci-gate` | passes only if every job above passed |

Set up once:

1. GitHub → Settings → Branches → protect `main`: require a pull request, require status check **`ci-gate`**, and
   require branches to be up to date. Disallow force pushes.
2. Railway: **Wait for CI** on both services (sections 3 and 4).
3. Vercel: the three repo secrets (section 5). Optionally an `environment: production` with required reviewers
   in GitHub to add a manual approval before each web deploy.
4. Optional repo variable `PRODUCTION_API_URL`: after the web deploy, `deploy.yml` polls `/readyz` and checks
   `/healthz/worker`, failing the run if either is unhealthy.
5. If the repo moves to a GitHub organisation, gitleaks needs a free `GITLEAKS_LICENSE` secret.

**`deploy.yml`** runs only when CI finished *successfully* for a push to `main`, checks out exactly the commit CI
tested, and deploys the web app. Railway deploys the API and worker itself once the checks pass. A failed lint,
test, migration, build or security job therefore blocks every production deploy.

Migrations still run on API start (`alembic upgrade head` in the Dockerfile CMD). CI proves they apply to an empty
database and match the models; it can't prove they are safe against production data or the running code, which
is the release checklist's job (item 4).

Dependabot (`.github/dependabot.yml`) opens weekly update PRs for pip, npm and Actions, and monthly for base images;
they go through the same CI.

## Monitoring and alerting

What runs where:

- **API and worker:** Sentry (when `SENTRY_DSN` is set) and OpenTelemetry (when `OTEL_EXPORTER_OTLP_ENDPOINT` is
  set). See INTEGRATIONS.md → Observability.
- **Worker:** the `monitor` beat task (every 5 minutes) stamps a heartbeat and evaluates the alert rules below.
  Counters live in Redis; recording a failure never raises.
- **External:** an uptime monitor (Better Stack, UptimeRobot, Checkly, …) on `/readyz` (API, Postgres, Redis) and
  `/healthz/worker` (503 when the heartbeat is older than `WORKER_HEARTBEAT_MAX_AGE_SECONDS`, default 900). A dead
  worker or beat can't alert on itself, so this external check is required. Sentry Crons also flags missed beat
  runs when Sentry is configured.

Alerts go to the log (`alert` event), to Sentry (one issue per alert key) and to `ALERT_WEBHOOK_URL`
(Slack-compatible incoming webhook). Each alert fires at most once per `ALERT_COOLDOWN_MINUTES` (default 60), says
what crossed which threshold, and carries a runbook line.

| Alert | Fires when (default) | Severity |
|---|---|---|
| Provider credentials rejected | ≥ `ALERT_PROVIDER_ERROR_THRESHOLD` (3) `auth` failures for one provider operation in ~1–2 h | critical |
| Provider rejecting requests | ≥ 3 `rejected`/`duplicate`/`config` failures for one operation | warning |
| Provider degraded | ≥ `ALERT_PROVIDER_TRANSIENT_THRESHOLD` (20) timeouts/429/5xx for one provider | warning |
| Celery task failing | ≥ `ALERT_TASK_FAILURE_THRESHOLD` (5) failures of one task | warning |
| Queue backlog | ≥ `ALERT_QUEUE_BACKLOG` (500) pending tasks | warning |
| Jobs failing | ≥ `ALERT_JOB_FAILURE_THRESHOLD` (5) failed jobs of one kind in the last hour | warning |
| Emails stuck in `sending` | any message in `sending` for over an hour | critical |
| Bounce rate (per workspace, 7 days, ≥ `ALERT_MIN_SENDS_FOR_RATE` = 100 real sends) | ≥ 3 % warning, ≥ 5 % critical | warning / critical |
| Complaint rate (same window) | ≥ 0.1 % warning, ≥ 0.3 % critical | warning / critical |
| AI spend | today's real spend ≥ `ALERT_AI_DAILY_BUDGET_USD` (0 = off) | warning |
| AI failure rate | ≥ `ALERT_AI_FAILURE_RATE` (20 %) of ≥ 10 calls in the last hour | warning |
| Database latency | `select 1` > `ALERT_DB_LATENCY_MS` (500) | warning |
| Database connections | ≥ 80 % of `max_connections` | critical |
| Connection pool exhausted | this process's pool fully checked out | warning |

Noise controls: transient provider errors only alert on volume; a workspace's own bad credentials (its Apollo,
search or IMAP key) are recorded as `tenant` and never page; rates aren't computed on fewer than 100 sends; and
simulated sends and events are excluded.

Not yet observed in a deployed environment: no alert has been delivered to a real Slack webhook or Sentry project.
Trigger one after the first deploy (e.g. set a bogus `APOLLO_API_KEY` on a staging worker and run a discovery
three times) to confirm delivery.

## Release checklist

1. CI is green on the pull request (`ci-gate`). Locally: `cd backend && ruff check . && pytest` (needs the compose
   Postgres and Redis) and `cd frontend && npm run typecheck && npm run lint && npm test && npm run build`.
2. If a provider adapter changed: `python -m app.live <provider>` with test credentials, and commit the evidence file.
3. If prompts changed: `python -m evals.run --strict` against the live model (requires `ANTHROPIC_API_KEY`; costs tokens).
4. Migrations are backwards compatible with the currently running code.
5. Merge to `main`. Railway deploys the API and worker after CI passes; `deploy.yml` deploys the web app.
6. Smoke test: `/readyz` returns ok; sign in; the Integrations page shows the expected platform services as
   configured; add and verify a sending domain in a test workspace; send one test campaign to an internal address.
7. Changing `EMAIL_TRANSPORT` (e.g. Resend → SES) makes every existing sending domain unusable until it is
   re-added and verified with the new provider. Plan it as a migration, not a config flip.

## Operations

- **Logs:** structured JSON (structlog) with request ids. Agent calls log the agent, prompt version, tokens, cost and latency.
- **Errors:** Sentry when `SENTRY_DSN` is set. **Traces:** OpenTelemetry (FastAPI, Celery, SQLAlchemy, outbound
  provider calls) when `OTEL_EXPORTER_OTLP_ENDPOINT` is set. **LLM traces:** Langfuse when its keys are set.
- **Alerts and health:** see Monitoring and alerting above.
- **Agent cost:** Settings → AI Research → Agent runs (admins) lists every call with tokens and cost.
- **Stuck work:** the `reconcile_stuck` task fails jobs left `running` by a crashed worker and releases messages
  stuck in `sending`. Idempotency keys prevent double sends on retry.
- **Sending domains:** the worker's beat schedule refreshes them every 10 minutes. Suspend a tenant's domain
  with `python -m app.cli domains suspend <domain> --reason …` (in the API or worker container).
- **Backups:** enable Neon point-in-time restore. Store `ENCRYPTION_KEY` and `SECRET_KEY` in a secrets manager.
- **Rotating `SECRET_KEY`** signs everyone out and invalidates outstanding unsubscribe links. Unsubscribe still
  works through the `List-Unsubscribe` mailto and reply detection. Rotate during a quiet period.
