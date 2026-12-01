# OutreachOS — Status

An honest account of what is built, how it was verified and what is not yet proven. Last updated 2026-12-01.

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
| Backend (pytest; unit, API and tenant isolation, against real Postgres and Redis) | 106 | `cd backend && pytest` |
| Frontend unit and component (Vitest) | 30 | `cd frontend && npm test` |
| Frontend end to end (Playwright, Chrome; full stack must be running) | 6 | `cd frontend && npm run test:e2e` |
| Agent evals | 23 cases | `cd backend && python -m evals.run` |

Lint and type checks pass: ruff for the backend, and `tsc` plus ESLint for the frontend. ESLint leaves 6
intentional warnings, all of them hard navigations via `window.location`.

## Not yet proven against live services

These adapters are written to the providers' documented APIs and tested against **mocked responses only**. Run
each against a sandbox account before relying on it:

- **Apollo.io** people search and field mapping
- **Resend** sending and Svix-signed webhooks
- **Amazon SES** raw send and SNS-signed webhooks
- **Sending-domain verification** (Resend Domains API, SES v2 identities): registration, DNS verification,
  refresh, removal, and a cross-tenant send attempt on the live stack. See AUDIT.md → Phase 1 progress for the
  exact checks. **B3 is not production-ready until these pass.**
- **IMAP** polling (Gmail and Microsoft 365)
- **Stripe** Checkout, customer portal and webhooks
- **Brave and Tavily** search
- **Anthropic.** Every agent ran in the simulator during development. Prompts and output schemas have not been
  evaluated against the live model. Do this first: `ANTHROPIC_API_KEY=… python -m evals.run --strict`.
- **Langfuse and OpenTelemetry** export

## Agent evals: read with care

- The datasets are **small**: 16 reply-classification cases, 3 research-faithfulness cases, 2 personalisation
  cases and 2 ICP cases. They catch regressions. They are not evidence of accuracy.
- All scoring is mechanical (schema validity, quote verification, cited signal ids, unsupported numbers); there
  is no LLM judge.
- Reply accuracy in **simulator mode is about 0.62**. The simulator is a keyword stub, so for example it labels
  out-of-office replies "other" and routes them to human review. This number says nothing about the live model.
  Unsubscribe recall is 1.0 in both modes, because opt-outs are caught by deterministic rules before any AI runs.

## Known limitations

See also [AUDIT.md](AUDIT.md) for open production blockers (notably: no integration has been run against a live provider,
including sending-domain verification).

- **Sending domains are per workspace** and must be verified with the active email provider before any send;
  the From address must be on one of them (checked server-side immediately before every send). All workspaces
  still share one provider account and its reputation; see AUDIT.md → "Shared provider account".
- **Domain suspension is operator-only** (`python -m app.cli domains suspend`). There is no automatic pause on
  bounce or complaint rates yet.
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
2. Test each provider in its sandbox (Apollo, Resend or SES, Stripe test mode, an IMAP mailbox).
3. Set up SPF, DKIM and DMARC for the sending domain, and confirm bounce and complaint webhooks suppress addresses.
4. Review the legal footer and unsubscribe flow with counsel for your target markets (CAN-SPAM, GDPR/PECR, CASL).
5. Load test discovery, research and drafting jobs at expected volumes. Watch agent cost per lead under
   Settings → Agent runs.
