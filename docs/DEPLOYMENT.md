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

## 5. Web on Vercel

1. Import the repo, **root directory `frontend`**. Vercel detects Next.js.
2. Set `BACKEND_URL=https://api.yourdomain.com`.
   **This is read at build time.** Next.js bakes `rewrites()` into the build, so redeploy the web app after
   changing it.
3. Add your domain, e.g. `https://app.yourdomain.com`.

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
| Observability | `SENTRY_DSN`, `OTEL_EXPORTER_OTLP_ENDPOINT`, `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_HOST`, `LOG_LEVEL`, `LOG_JSON=true` |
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

## Release checklist

1. `cd backend && ruff check app tests evals && pytest` passes (needs local Postgres and Redis from compose).
2. `cd frontend && npm run typecheck && npm run lint && npm test && npm run build` passes.
3. If prompts changed: `python -m evals.run --strict` against the live model (requires `ANTHROPIC_API_KEY`; costs tokens).
4. Migrations are backwards compatible with the currently running code.
5. Deploy API, then worker, then web.
6. Smoke test: `/readyz` returns ok; sign in; the Integrations page shows the expected platform services as
   configured; add and verify a sending domain in a test workspace; send one test campaign to an internal address.
7. Changing `EMAIL_TRANSPORT` (e.g. Resend → SES) makes every existing sending domain unusable until it is
   re-added and verified with the new provider. Plan it as a migration, not a config flip.

## Operations

- **Logs:** structured JSON (structlog) with request ids. Agent calls log the agent, prompt version, tokens, cost and latency.
- **Errors:** Sentry when `SENTRY_DSN` is set. **Traces:** OpenTelemetry (FastAPI + SQLAlchemy) when
  `OTEL_EXPORTER_OTLP_ENDPOINT` is set. **LLM traces:** Langfuse when its keys are set.
- **Agent cost:** Settings → AI Research → Agent runs (admins) lists every call with tokens and cost.
- **Stuck work:** the `reconcile_stuck` task fails jobs left `running` by a crashed worker and releases messages
  stuck in `sending`. Idempotency keys prevent double sends on retry.
- **Sending domains:** the worker's beat schedule refreshes them every 10 minutes. Suspend a tenant's domain
  with `python -m app.cli domains suspend <domain> --reason …` (in the API or worker container).
- **Backups:** enable Neon point-in-time restore. Store `ENCRYPTION_KEY` and `SECRET_KEY` in a secrets manager.
- **Rotating `SECRET_KEY`** signs everyone out and invalidates outstanding unsubscribe links. Unsubscribe still
  works through the `List-Unsubscribe` mailto and reply detection. Rotate during a quiet period.
