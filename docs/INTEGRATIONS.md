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
(app.tavily.com). Research always reads the company's own website. Search adds news and third-party pages.
Every signal's quote is checked against the fetched page text, and unsupported signals are discarded.

## Sending email

Set `EMAIL_TRANSPORT` to one of:

| Value | Use |
|---|---|
| `dev_sink` | Default in development. Nothing leaves the server; messages and events are marked `simulated`. Refused in production. |
| `resend` | `RESEND_API_KEY`. Verify your sending domain in Resend (SPF, DKIM). |
| `ses` | AWS credentials via the standard chain, `AWS_REGION`, optional `SES_CONFIGURATION_SET`. Verify the domain in SES and leave the sandbox. |

Also set `MESSAGE_ID_DOMAIN` to your sending domain so `Message-ID` headers match it, which helps threading
and reputation.

Every send includes `List-Unsubscribe` (an HTTPS one-click link plus a mailto) and `List-Unsubscribe-Post`.
The link is signed with `SECRET_KEY` and served at `API_BASE_URL/api/v1/public/unsubscribe/…`. Every message
ends with a footer containing the sender's legal name, postal address and the unsubscribe link. Campaigns cannot launch without a sender name, sender email and postal
address. The Integrations page has a domain checker for SPF, DKIM and DMARC.

### Delivery webhooks
Without these, bounces and complaints are not recorded and those addresses are not suppressed.

- **Resend:** add a webhook to `/api/v1/webhooks/resend` for `email.delivered`, `email.bounced`,
  `email.complained` and `email.failed`. Put its signing secret (`whsec_…`) in `RESEND_WEBHOOK_SECRET`. Signatures
  are verified with Svix.
- **SES:** in the configuration set, publish Delivery, Bounce, Complaint and Reject events to an SNS topic, and
  subscribe `/api/v1/webhooks/ses` over HTTPS. The SNS signature is verified using the AWS certificate (only
  `sns.*.amazonaws.com` certificate URLs are accepted), and the subscription is confirmed automatically.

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
| Sentry | `SENTRY_DSN` | Unhandled exceptions from the API and from Celery tasks |
| OpenTelemetry | `OTEL_EXPORTER_OTLP_ENDPOINT` | Traces for FastAPI requests and SQLAlchemy queries (OTLP/HTTP); services `outreachos-api` and `outreachos-worker` |
| Langfuse | `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_HOST` | One generation per agent call, with prompt version, usage and output |
| Logs | `LOG_LEVEL`, `LOG_JSON` | Structured logs with request ids |

All of these are best-effort: if they fail, the request still succeeds.
