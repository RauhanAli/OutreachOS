# OutreachOS — Integrations

Every integration is optional in development. When a credential is missing, the feature reports itself as
**not configured** (or, in development only, uses a clearly labelled simulator or demo fixture). It never
invents data.

There are two places to put credentials:

- **Platform level** (environment variables on the API and worker): used by every workspace.
- **Workspace level** (Integrations page, admins only): Apollo, Brave, Tavily and IMAP. These override the
  platform key for that workspace. Secrets are Fernet-encrypted with `ENCRYPTION_KEY` and are never returned by
  the API. The page's **Test** button calls the provider to check them.

## AI — Anthropic

| Variable | Notes |
|---|---|
| `ANTHROPIC_API_KEY` | console.anthropic.com → API keys |
| `ANTHROPIC_MODEL` | Default `claude-opus-5-5` |
| `ANTHROPIC_EFFORT` | Default `medium` |

All agents go through `run_agent` (`backend/app/agents/llm.py`), which validates output against a Pydantic
schema and records tokens and cost in `agent_runs`. Without a key, development uses a deterministic simulator
and every output is marked `simulated`. Outside development (`ALLOW_SIMULATED_AI` off), AI features fail with
"not configured" instead.

## Lead data — Apollo.io

`APOLLO_API_KEY` (or per workspace). Create it under Apollo → Settings → Integrations → API, as a master key with
People Search and Enrichment.

- Discovery calls people search with the approved ICP's filters, then upserts companies and contacts with
  provenance (`provider`, `ref`, `fetched_at`, `fields`).
- `email_status` is mapped from Apollo's own status. Apollo's `guessed` / `extrapolated` become `guessed`,
  which the UI never shows as verified. Campaigns only send to `verified` and `unverified` addresses (plus demo addresses to the dev sink); `guessed`, `invalid` and `unavailable` are never sent to.
- Without a key, development offers **demo data**: fictional companies on reserved `.example` domains, badged
  "Demo" and never sent to a real transport. `ALLOW_DEMO_DATA` is off outside development.

## Web search for research — Brave or Tavily

`BRAVE_SEARCH_API_KEY` (api.search.brave.com, a Web Search subscription token) and/or `TAVILY_API_KEY`
(app.tavily.com). A failed search never fails research: it returns no results and is recorded for alerting. Brave
reports an invalid key as HTTP 422 `SUBSCRIPTION_TOKEN_INVALID` (verified live), which is treated as an auth
failure. Research always reads the company's own website. Search adds news and third-party pages.
Every signal's quote is checked against the fetched page text, and unsupported signals are discarded.

## Sending email

Set `EMAIL_TRANSPORT` to one of:

| Value | Use |
|---|---|
| `dev_sink` | Default in development. Nothing leaves the server; messages and events are marked `simulated`. Refused in production. |
| `resend` | `RESEND_API_KEY` with **full access** (sending-only keys can't manage domains). Optional `RESEND_DOMAIN_REGION`. |
| `ses` | AWS credentials via the standard chain, `AWS_REGION`, optional `SES_CONFIGURATION_SET`. Leave the SES sandbox. |

Also set `MESSAGE_ID_DOMAIN` to the platform's own sending domain (used for system mail and `Message-ID`
headers). Verify that domain yourself in the provider console; tenants can never register it, its parent or its
subdomains. List any other platform domains in `RESERVED_SENDING_DOMAINS`.

### Sending domains (per workspace)

Customers don't touch the provider console. Each workspace adds its own domains under **Settings → Workspace →
Sending domains**, and OutreachOS creates the identity in the platform's Resend or SES account:

1. An admin enters a domain (ideally a subdomain such as `mail.acme.com`, to keep cold outreach reputation off the
   main domain). It is claimed for that workspace only; no other workspace can register it, a parent of it or a
   subdomain of it.
2. The page shows the DNS records to publish:
   * **Resend:** an MX and an SPF TXT record on `send.<domain>` (bounce/return path) and a DKIM TXT record on
     `resend._domainkey.<domain>`.
   * **SES:** three DKIM CNAMEs (`<token>._domainkey.<domain>` → `<token>.dkim.amazonses.com`) and, recommended,
     an MX and SPF TXT on `bounce.<domain>` (custom MAIL FROM, for SPF alignment).
   * **DMARC** (both): a TXT on `_dmarc.<organisational domain>`, e.g. `v=DMARC1; p=none; rua=mailto:…`.
     Gmail and Yahoo require DMARC for bulk senders. Keep an existing record if there is one; tighten to
     `p=quarantine` once SPF and DKIM pass.
3. Verification is whatever the provider reports. "Check now" asks the provider to re-check; a background task
   also checks pending domains every 10 minutes and re-checks verified ones every 6 hours. DNS can take up to
   72 hours; claims never verified within 72 hours lapse.
4. The sender email on the workspace and on campaigns must be on a domain registered to the workspace. Sending
   additionally requires the domain to be **verified with the current transport** and not suspended; this is
   re-checked from the database immediately before every send and every manual reply. Until then sends are
   deferred (retried hourly), not failed.
5. Removing a domain deletes it at the provider first. If the provider can't be reached, nothing is removed.

Under `dev_sink`, domains are marked verified immediately with a **Simulated** badge. A simulated verification
is never accepted by a real transport, and switching `EMAIL_TRANSPORT` requires re-adding domains.

Operators can suspend a domain (abuse, complaint spikes), which stops sending at once:
`python -m app.cli domains suspend mail.acme.com --reason "complaint rate 0.6%"` (`unsuspend`, `refresh` and
`list` also exist). Every change is written to the workspace's audit log.

**SES IAM permissions:** use the least-privilege policy in
[`deploy/aws/ses-iam-policy.json`](../deploy/aws/ses-iam-policy.json) (replace `REGION`, `ACCOUNT_ID`,
`CONFIGURATION_SET_NAME`, `SNS_TOPIC_NAME`). It allows `ses:SendEmail`/`ses:SendRawEmail` only through your
configuration set, identity create/get/delete and MAIL FROM, `ses:GetAccount` (live checks) and
`sns:GetTopicAttributes` on your topic. It covers every SES call the code makes; it has **not yet been validated
against a real AWS account** (run `aws accessanalyzer validate-policy` and the live checks with a role that has
only this policy).

Every send includes `List-Unsubscribe` (an HTTPS one-click link plus a mailto) and `List-Unsubscribe-Post`.
The link is signed with `SECRET_KEY` and served at `API_BASE_URL/api/v1/public/unsubscribe/…`. Every message
ends with a footer containing the sender's legal name, postal address and the unsubscribe link. Campaigns cannot launch without a sender name, a sender email on a verified sending domain and a postal
address. The Integrations page has a domain checker for SPF, DKIM and DMARC.

### Delivery webhooks
Without these, bounces and complaints are not recorded and those addresses are not suppressed.

- **Resend:** add a webhook to `/api/v1/webhooks/resend` for `email.delivered`, `email.bounced`,
  `email.complained` and `email.failed`. Put its signing secret (`whsec_…`) in `RESEND_WEBHOOK_SECRET`. Signatures
  are verified with Svix.
- **SES:** in the configuration set, publish Delivery, Bounce, Complaint and Reject events to an SNS topic, and
  subscribe `/api/v1/webhooks/ses` over HTTPS. The SNS signature is verified using the AWS certificate (only
  `sns.*.amazonaws.com` certificate URLs are accepted), and the subscription is confirmed automatically.
  Set `SES_SNS_TOPIC_ARN` to that topic's ARN: messages from any other topic are rejected (a valid SNS signature
  only proves AWS sent the message, not that it came from your topic). Required in production.

Hard bounces and complaints add the address to the workspace's suppression list.

## Receiving replies

Choose one or both.

### IMAP (per workspace)
Integrations → Mailbox (IMAP): host, port, username and an app password.

- Google Workspace: `imap.gmail.com`, port 993, an App Password (requires 2-step verification).
- Microsoft 365: `outlook.office365.com`, port 993.

The worker polls every 2 minutes and stores the last UID in `integrations.cursor`, so mail is not processed
twice. Replies are matched to the sent message via `In-Reply-To` / `References`, falling back to the sender's
address.

### Signed inbound webhook (platform)
For mail-routing services (Postmark, SendGrid Inbound Parse, Cloudflare Email Workers…) with a small adapter.
Set `INBOUND_WEBHOOK_SECRET`, then POST JSON to `/api/v1/webhooks/inbound-email`:

```json
{
  "from": "jane@acme.com",
  "to": "you@yourdomain.com",
  "subject": "Re: …",
  "text": "plain-text body",
  "message_id": "<abc@mail.acme.com>",
  "in_reply_to": "<id-of-our-message@yourdomain.com>",
  "references": ["<…>"],
  "headers": {}
}
```

Headers:

- `X-OutreachOS-Timestamp`: Unix seconds. Requests more than 5 minutes old are rejected.
- `X-OutreachOS-Signature`: hex HMAC-SHA256 of `"{timestamp}." + raw body` using the secret. A `sha256=` prefix is accepted.

```bash
ts=$(date +%s)
sig=$(printf '%s.%s' "$ts" "$(cat body.json)" | openssl dgst -sha256 -hmac "$INBOUND_WEBHOOK_SECRET" -hex | awk '{print $2}')
curl -X POST https://api.yourdomain.com/api/v1/webhooks/inbound-email \
  -H "Content-Type: application/json" -H "X-OutreachOS-Timestamp: $ts" -H "X-OutreachOS-Signature: $sig" \
  --data-binary @body.json
```

Duplicates (same `message_id`) are ignored.

## Billing — Stripe

| Variable | Notes |
|---|---|
| `STRIPE_SECRET_KEY` | Dashboard → Developers → API keys |
| `STRIPE_PRICE_STARTER`, `STRIPE_PRICE_GROWTH`, `STRIPE_PRICE_AGENCY` | Monthly recurring price ids (`price_…`) |
| `STRIPE_WEBHOOK_SECRET` | From the webhook endpoint below |
| `PLANS_JSON` (optional) | Override plan names, prices and limits |
| `TRIAL_DAYS` (optional) | Trial length for new subscriptions |

Register `/api/v1/webhooks/stripe` for `checkout.session.completed`, `customer.subscription.created`,
`customer.subscription.updated`, `customer.subscription.deleted` and the `invoice.*` events (at minimum
`invoice.paid`, `invoice.payment_failed`, `invoice.finalized`). Subscription state changes **only** from verified
webhooks, never from the browser's redirect. Checkout and the customer portal are created server-side.

Local testing: `stripe listen --forward-to localhost:8000/api/v1/webhooks/stripe`, then use the printed
`whsec_…` as `STRIPE_WEBHOOK_SECRET`.

## Observability

| Tool | Variables | What you get |
|---|---|---|
| Sentry | `SENTRY_DSN`, `SENTRY_TRACES_SAMPLE_RATE` (default 0.1) | Unhandled exceptions from the API and Celery tasks, beat-schedule check-ins (Sentry Crons), one issue per alert. Authorization, cookie, API-key and webhook-signature headers are scrubbed. Release from `GIT_SHA` / `RAILWAY_GIT_COMMIT_SHA` / `VERCEL_GIT_COMMIT_SHA`. |
| OpenTelemetry | `OTEL_EXPORTER_OTLP_ENDPOINT`, `OTEL_SERVICE_NAME` | Traces (OTLP/HTTP) for FastAPI requests, Celery tasks, SQLAlchemy queries and every outbound provider call (httpx: Anthropic, Apollo, Resend, Stripe, search; botocore: SES/SNS). Services `outreachos-api` and `outreachos-worker`. |
| Alerts | `ALERT_WEBHOOK_URL` and `ALERT_*` thresholds | See DEPLOYMENT.md → Monitoring and alerting |
| Langfuse | `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_HOST` | One generation per agent call, with prompt version, usage and output |
| Logs | `LOG_LEVEL`, `LOG_JSON` | Structured logs with request ids; `provider_failure`, `task_failed`, `alert` events |

All of these are best-effort: if they fail, the request still succeeds.

## Live integration testing

Mocked tests prove our code handles each documented response. Only a real request proves the integration works.
`backend/app/live` runs real requests through the application's own adapters and records the outcome, with secrets
redacted, in `docs/live-results/<timestamp>-<label>.json` so it can be committed as evidence.

```bash
cd backend
python -m app.live --list                       # every check, and which ones cost money
python -m app.live                              # all providers with credentials; free checks only
python -m app.live anthropic apollo --spend     # also checks that cost money/credits (one AI call pair, one search)
```

Rules the harness enforces:

- A provider without credentials is `not_run`, never `passed`. A success-path check only passes after a real
  request succeeds.
- Spending checks need `--spend`. Stripe checks refuse any key that isn't `sk_test_`/`rk_test_`.
- Invalid-credential checks use a deliberately bogus key against the real API, and timeout checks use a real,
  deliberately too short client timeout. Rate limits are **not** provoked and outages can't be induced; those
  paths are covered by `tests/test_provider_failure_modes.py`.
- No check emails anyone. Mail is only sent by the explicit `domain send` command, and only to provider test
  mailboxes (`*@resend.dev`, `*@simulator.amazonses.com`) or addresses in `LIVE_TEST_RECIPIENTS` (your own
  inboxes).

| Provider | Checks |
|---|---|
| Anthropic | key + model reachable (records rate-limit headers); real 401 mapped to a credentials error without retry; real timeout mapped; `--spend`: two real reply classifications through `run_agent`, checking output validation, request ids and that recorded cost ≥ the published-rate floor |
| Apollo | `/auth/health`; real 401; real timeout; `--spend`: one People API Search (no enrichment credits) |
| Resend | full-access key lists domains; real 401 → `auth`; real timeout → transient |
| SES | `GetAccount` (sandbox/production access, quota, enforcement status); real invalid credentials → `auth`; real timeout; SNS topic exists and has a confirmed subscription |
| Stripe | test-mode key; configured prices exist, active, recurring; webhook endpoint registered with the needed events; real 401; **subscription lifecycle** (below); hosted Checkout is a manual step |
| Search | `--spend`: one query; invalid platform key → no results, recorded as `auth` |

### Sending-domain checklist (B3)

Use a domain you control and can publish DNS for (a dedicated test subdomain is ideal). The harness creates two
workspaces in a dedicated organisation ("LiveCheck A" owns the domain, "LiveCheck B" is the attacker).

```bash
P=resend   # or ses; EMAIL_TRANSPORT and that provider's credentials must be set
D=lc.yourdomain.com
python -m app.live domain register     --provider $P --domain $D   # prints the DNS records to publish
python -m app.live domain status       --provider $P --domain $D   # repeat until verified
python -m app.live domain send         --provider $P --domain $D --to delivered@resend.dev   # or success@simulator.amazonses.com
python -m app.live domain send         --provider $P --domain $D --to bounced@resend.dev     # bounce@simulator.amazonses.com
python -m app.live domain send         --provider $P --domain $D --to complained@resend.dev  # complaint@simulator.amazonses.com
python -m app.live domain events       --provider $P                # needs the webhook endpoint public (e.g. a tunnel)
python -m app.live domain cross-tenant --provider $P --domain $D   # B forces A's domain; transport must never be called
python -m app.live domain suspend      --provider $P --domain $D
python -m app.live domain subdomain    --provider $P --domain $D   # SES: also records whether inheritance is reported
python -m app.live domain duplicate    --provider $P --domain <a domain registered in ANOTHER account>
python -m app.live domain remove       --provider $P --domain $D   # confirms the identity is gone at the provider
```

For SES, also confirm `SentLast24Hours` did not increase from the cross-tenant step (the harness prints before
and after values; the counter is eventually consistent) and that the bounce/complaint events arrived through SNS
with a verified signature from the pinned topic.

### Stripe lifecycle (test mode)

`python -m app.live stripe` with `STRIPE_SECRET_KEY=sk_test_…`, `STRIPE_PRICE_STARTER` and `STRIPE_PRICE_GROWTH`
set. On a Stripe test clock: subscribe with card 4242 → upgrade (prorated) → downgrade → switch to a failing
card → advance past renewal (payment fails, `past_due`) → cancel. Every real event Stripe emitted is then signed
with the webhook secret and fed through `verify_webhook` + `handle_event`, then replayed a second time to prove
duplicates are ignored, and the resulting subscription status, plan and invoice history are checked. The test
clock (and its customer) is deleted afterwards.

Hosted Checkout needs a browser: in the app (test mode) go to Billing → choose a plan → pay with
`4242 4242 4242 4242`; then confirm the plan in the app and the `checkout.session.completed` delivery in the Stripe
dashboard. For the webhook leg locally: `stripe listen --forward-to localhost:8000/api/v1/webhooks/stripe`.
