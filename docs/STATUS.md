# OutreachOS — Status

An honest account of what is built, how it was verified and what is not yet proven. Last updated 2026-12-02.

**Production readiness: not ready.** No provider integration has completed a successful live request yet, because
no provider credentials have been available. Every claim below names its evidence.

## How to read the status columns

| Column | Means | Evidence required |
|---|---|---|
| **Implemented** | Code exists and is wired into the product | The code |
| **Automated tests** | Tests pass against mocked provider responses (respx, botocore Stubber, fakes) and real Postgres/Redis | `pytest` / `npm test` output |
| **Live tested** | A **real request to the real provider succeeded** and behaved as expected, recorded in `docs/live-results/` | A `passed` result for the success-path check in a committed evidence file |
| **Production verified** | Observed working in the production deployment with production credentials | A dated production observation |

"Error paths live" means only the failure handling was exercised against the real API (a real 401 from a bogus
key, a real network timeout). That proves our error mapping, **not** that the integration works, so those rows
are still "No" under Live tested.

## Integrations

| Integration | Implemented | Automated tests | Live tested | Production verified |
|---|---|---|---|---|
| Anthropic (agents, cost tracking) | Yes | Pass | **No.** Error paths live (real 401 → credentials error, no retry; real timeout) | No |
| Apollo people search | Yes | Pass | **No.** Error paths live (real 401, real timeout) | No |
| Resend sending + webhooks | Yes | Pass | **No.** Error paths live (real 401 → `auth`, real timeout) | No |
| Resend sending domains (B3) | Yes | Pass | **No.** Domain cycle not run | No |
| Amazon SES sending + SNS webhooks | Yes | Pass | **No.** Error paths live (real `UnrecognizedClientException` → `auth`, real timeout) | No |
| SES sending domains (B3) | Yes | Pass | **No.** Domain cycle not run | No |
| Stripe billing + webhooks | Yes | Pass | **No.** Error path live (real 401 `AuthenticationError`) | No |
| Brave search | Yes | Pass | **No.** Error path live (real 422 invalid-token → `auth`; see below) | No |
| Tavily search | Yes | Pass | No | No |
| IMAP (Gmail / Microsoft 365) | Yes | Pass | **No.** Phase 0 reached Gmail's login prompt only | No |
| Sentry | Yes | Pass (header scrubbing) | No (no DSN) | No |
| OpenTelemetry | Yes | Pass (DB spans emitted to an in-memory exporter) | No (no collector) | No |
| Langfuse | Yes | Not tested | No | No |
| CI (GitHub Actions) | Yes | Every job's commands pass locally (see below) | **Never run on GitHub** | No |

Latest evidence: [`docs/live-results/20261202T110427Z-providers.json`](live-results/20261202T110427Z-providers.json)
(all providers) and [`20261202T110504Z-providers.json`](live-results/20261202T110504Z-providers.json) (search,
after the Brave fix). Run them yourself with `cd backend && python -m app.live` (see INTEGRATIONS.md → Live
integration testing).

**Found by the live run (fixed):** Brave rejects an invalid key with HTTP **422** `SUBSCRIPTION_TOKEN_INVALID`, not
401/403, so a revoked platform Brave key would have been recorded as a bad request rather than an auth failure
and would not have paged anyone. Now classified as `auth` and verified against the real API.

### Per-provider check matrix (B6)

`Live` = verified against the real API. `Mocked` = automated test only. `—` = not done.

| Check | Anthropic | Apollo | Resend | SES | Stripe | Search (Brave) |
|---|---|---|---|---|---|---|
| Authentication (valid key) | — | — | — | — | — | — |
| Connectivity / successful request | — | — | — | — | — | — |
| Invalid credentials | Live | Live | Live | Live | Live | Live |
| Rate limit (429) | Mocked | Mocked (retry, `retry-after` capped at 30 s) | Mocked | Mocked | Mocked | Mocked |
| Timeout | Live | Live | Live | Live | Mocked | Mocked |
| Retries | Mocked (SDK `max_retries=3`) | Mocked (2 retries on 429/502/503/504) | Mocked (idempotency key; reconciler) | Mocked | Mocked (`max_network_retries=2`) | n/a (degrades to no results) |
| Provider outage (5xx) | Mocked | Mocked | Mocked | Mocked | Mocked | Mocked |
| Cost / usage tracking | Mocked (cost incl. cache writes) | — (credits computed, not stored) | n/a | n/a | n/a | — |
| Failure recorded for alerting | Mocked | Mocked | Mocked | Mocked | Mocked | Live |

Rate limits are deliberately not provoked live (that would hammer a shared account and can get keys flagged) and
outages can't be induced; both are covered by `tests/test_provider_failure_modes.py`.

### B3 live verification checklist (still open)

B3 is code-complete and **not production-ready** until these pass. Each is one command of the domain harness
(`python -m app.live domain <action> --provider resend|ses --domain <test domain>`), which writes evidence to
`docs/live-results/`.

| Step | Resend | SES |
|---|---|---|
| Register a real test domain (`register`) | Not run | Not run |
| Publish DNS, verify (`status`) | Not run | Not run |
| DKIM + custom MAIL FROM records | n/a | Not run |
| Send to a test inbox and confirm delivery (`send`, `events`) | Not run | Not run |
| Bounce and complaint notifications (`send --to bounced@resend.dev` / `bounce@simulator.amazonses.com`, then `events`) | Not run | Not run |
| SNS signature + topic pinning on a real notification | n/a | Not run |
| Cross-tenant send blocked, provider receives nothing (`cross-tenant`) | Not run | Not run |
| Suspension and unsuspension (`suspend`) | Not run | Not run |
| Subdomain ownership / inheritance (`subdomain`) | Not run | Not run |
| Already-registered domain → `domain_unavailable`, not an auth error (`duplicate`) | Not run | Not run |
| Removal deletes the provider identity (`remove`) | Not run | Not run |
| Least-privilege IAM policy (`deploy/aws/ses-iam-policy.json`) | n/a | Written; not validated against AWS |

The duplicate-vs-auth distinction is implemented from Resend's documented error names (`validation_error` with
"already registered" vs `missing_api_key`/`invalid_api_key`/`restricted_api_key`/...) and the real 401 for a bad
key is verified live; the duplicate response itself has not been observed live.

## Built and verified end to end (locally)

The whole journey was run through the web proxy against a real Postgres, Redis and Celery worker. It used the
AI simulator, demo lead data and the dev email sink, because no provider keys were configured:

register → website analysis → ICP generation and approval → demo discovery → research → scoring → campaign plan →
enrol → drafts → launch blocked until approval and compliance confirmation → send (simulated) → replies
classified → opportunity created → analytics.

Checks along the way:

- Launch is refused with `not_ready` before human approval and without the compliance confirmation.
- An "unsubscribe" reply is rule-classified and the address is suppressed.
- An "interested" reply creates a pipeline opportunity.
- Measured analytics stay at 0 while simulated activity is reported separately.
- Another workspace's id returns 404. Logout clears all cookies.

## Automated tests

| Suite | Count | Command |
|---|---|---|
| Backend (pytest; unit, API, tenant isolation, provider failure modes, monitoring, migrations; real Postgres and Redis) | 168 | `cd backend && pytest` |
| Frontend unit and component (Vitest) | 30 | `cd frontend && npm test` |
| Frontend end to end (Playwright, Chrome; full stack must be running) | 6 | `cd frontend && npm run test:e2e` (not in CI) |
| Agent evals | 23 cases | `cd backend && python -m evals.run` |

Lint and type checks pass: ruff for the backend, and `tsc` plus ESLint for the frontend. ESLint leaves 6
intentional warnings, all of them hard navigations via `window.location`. `pip-audit` and
`npm audit --omit=dev --audit-level=high` report no known vulnerabilities (2026-12-02).

## CI/CD (B7)

`.github/workflows/ci.yml` runs on every pull request and push to `main`: backend lint, backend tests,
migration validation, frontend typecheck/lint/unit tests/production build, Docker image builds with a production
config guard check, and security checks (pip-audit, npm audit, gitleaks). A `ci-gate` job fails unless all of
them pass. `.github/workflows/deploy.yml` deploys only after CI succeeds on `main`.

| Job | Implemented | Verified locally (2026-12-02) | Run on GitHub |
|---|---|---|---|
| Backend lint | Yes | Pass | No |
| Backend tests | Yes | Pass (165 + 3 migration tests) | No |
| Migrations (single head, models match, down/up round trip, `upgrade head`, SQL render) | Yes | Pass | No |
| Frontend typecheck, lint, unit, build | Yes | Pass | No |
| Docker images + production guard | Yes | Both images build locally; the production image refuses to boot without SECRET_KEY | No |
| pip-audit, npm audit | Yes | Pass (0 vulnerabilities) | No |
| gitleaks secret scan | Yes | **Not run locally** | No |
| Deploy gate (Vercel via CLI after CI; Railway "Wait for CI") | Yes | Not run; needs secrets and Railway setting | No |

## Monitoring and alerting

Implemented (`backend/app/services/monitoring.py`, `core/observability.py`), covered by automated tests, **not yet
observed in a deployed environment**: Sentry (API + Celery, credential headers scrubbed, beat check-ins),
OpenTelemetry (FastAPI, Celery, SQLAlchemy, outbound httpx and botocore calls), worker heartbeat with
`/healthz/worker`, and deduplicated alerts for provider auth/rejection failures, provider transient-error volume,
Celery task failures, queue backlog, failed jobs, messages stuck in `sending`, per-workspace bounce and complaint
rates, AI daily spend and failure rate, database latency, connection saturation and pool exhaustion. See
DEPLOYMENT.md → Monitoring and alerting.

## Agent evals: read with care

- The datasets are **small**: 16 reply-classification cases, 3 research-faithfulness cases, 2 personalisation
  cases and 2 ICP cases. They catch regressions. They are not evidence of accuracy.
- All scoring is mechanical (schema validity, quote verification, cited signal ids, unsupported numbers); there
  is no LLM judge.
- Reply accuracy in **simulator mode is about 0.62**. The simulator is a keyword stub, so for example it labels
  out-of-office replies "other" and routes them to human review. This number says nothing about the live model.
  Unsubscribe recall is 1.0 in both modes, because opt-outs are caught by deterministic rules before any AI runs.

## Known limitations

See also [AUDIT.md](AUDIT.md) for open production blockers (notably: no integration has completed a successful live
request, including sending-domain verification).

- **Sending domains are per workspace** and must be verified with the active email provider before any send;
  the From address must be on one of them (checked server-side immediately before every send). All workspaces
  still share one provider account and its reputation; see AUDIT.md → "Shared provider account".
- **Domain suspension is operator-only** (`python -m app.cli domains suspend`). Bounce and complaint rates now
  raise alerts per workspace, but nothing pauses sending automatically yet.
- **Single sending identity per campaign.** No mailbox rotation, warm-up or inbox placement testing.
- **No open or click tracking**, by design (privacy and deliverability). Analytics cover sent, delivered,
  bounced, replied, positive replies, meetings and pipeline value.
- **Reply matching** uses `In-Reply-To` / `References`, falling back to the sender's address. A reply from a
  different address than the one emailed goes to the inbox unmatched.
- **Lead data** comes from Apollo only. The provider interface (`integrations/leads/base.py`) is ready for
  others, but none are implemented.
- **Research** reads the company website plus search results. JavaScript-only sites may yield little text, since
  there is no headless browser.
- **Rate limits** cover only the auth endpoints (register, login per IP and per email, forgot and reset password).
  They use Redis and fail open if Redis is down. Other endpoints are bounded by plan usage limits, not request rates.
- **Celery beat** must run as exactly one instance (see DEPLOYMENT.md).
- **No SSO or SAML, and no 2FA.** Email and password authentication only.
- **Email verification at signup** is not implemented (`users.email_verified_at` exists but nothing sets it). Password reset works, and links are shown on screen in
  development.
- **Exports:** a full workspace JSON export exists. CSV export of contacts does not.
- **Mobile:** the app is responsive, but the pipeline board and wide tables are designed for desktop.

## Before a production launch

1. Run the evals against the live model and expand the datasets with real, consented examples.
2. Run `python -m app.live --spend` with test credentials for every provider, the B3 domain checklist above for the
   chosen email provider, and the Stripe lifecycle; commit the evidence files.
3. Push the branch and confirm every CI job passes on GitHub; set the deploy secrets and Railway "Wait for CI".
4. Set up SPF, DKIM and DMARC for the sending domain, and confirm bounce and complaint webhooks suppress addresses.
5. Review the legal footer and unsubscribe flow with counsel for your target markets (CAN-SPAM, GDPR/PECR, CASL).
6. Load test discovery, research and drafting jobs at expected volumes. Watch agent cost per lead under
   Settings → Agent runs.
