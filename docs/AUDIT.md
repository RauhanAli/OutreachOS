# OutreachOS — Pre-launch technical audit

Date: 2026-12-01 · Scope: whole repository at commit `3f9f55f` ("mvp complete") · Method: read the backend,
frontend, models, workers, agents, tests and deployment config; ran the test suites; did not run anything against
live providers (no credentials are configured).

Evidence gathered locally:

| Check | Result |
|---|---|
| `ruff check app tests evals` | clean |
| `pytest` (real Postgres + Redis) | 54 passed (106 after Phase 0 + B3) |
| `tsc --noEmit` | clean |
| `npm test` (Vitest) | 30 passed |
| Playwright e2e | not run in this audit (needs full stack + Chrome) |
| Live provider calls (Anthropic, Apollo, Resend, SES, Stripe, IMAP, Brave/Tavily) | **never exercised**; all adapter tests use mocked HTTP |

Re-audit 2026-12-02 (B6/B7, branch `audit/phase0-fixes`): ruff clean; `pytest` 168 passed; Vitest 30 passed;
`tsc`, ESLint (6 warnings), `next build` pass; pip-audit and npm audit report 0 vulnerabilities. Live harness run
against the real APIs: every **error path** verified, **no success path** (no credentials available). See section 6.

Bottom line: the codebase is well structured, honest about simulation, and the tenant boundary is applied
consistently. It is **not production-ready**. There is one data-integrity defect in the email dispatcher that can
send duplicate cold emails, two server-side request forgery / multi-tenant issues, and no integration has been
proven against a live provider.

Legend for classification:

1. Fully implemented and tested
2. Implemented, partially tested
3. UI only / mocked
4. Missing
5. Implemented with known limitations

---

## 1. Implementation audit

### 1.1 Feature classification

| Area | Class | Evidence and notes |
|---|---|---|
| **Website analysis → business profile** | 2 | `agents/graphs.py` business graph (SSRF-safe fetch → extract), human approval state. Exercised only with the simulator in `test_full_journey`. Live-model prompt quality unproven. |
| **ICP generation and approval** | 2 | `services/business.py`, `routes/business.py`; validators tested (`test_icp_validators`). Approval is a persisted state. Live model unproven. |
| **Apollo lead discovery** | 5 (mock-tested only) | `integrations/leads/apollo.py`. Tested against a mocked transport only. **Bugs:** ICP countries are ISO codes (`US`) passed unchanged to `organization_locations[]`, which matches location *names*; all industries + keywords are concatenated into one `q_keywords` string, which over-constrains the search and is likely to return few or no results. Credits used are computed but not stored. |
| **Contact verification** | 5 | Only Apollo's own `email_status` is used (mapping tested: `test_email_status_mapping_never_upgrades_guesses`). No independent verifier (MX/SMTP check or ZeroBounce-style service). `unverified` addresses are sendable. |
| **Dedup and provenance** | 1 | `services/discovery.py` dedups by provider ref → email → company+name; provenance arrays capped at 10. Covered by the journey test. |
| **Evidence-backed research** | 2 | `services/research.py` + `guards.quote_in_source`; fabricated quotes discarded (`test_research_signals_with_fabricated_quotes_are_discarded`). Search-result signals are verified against the *snippet*, not the page. No headless browser, so JS-only sites yield little. |
| **Lead scoring and provenance** | 1 | `services/scoring.py`: deterministic, each criterion tagged `provider_data` / `verified_evidence` / `ai_assessment`. Tested. Minor: `scoring_weights` accepts negative or arbitrary integers. |
| **Personalised email generation** | 2 | `campaigns.draft_enrollment`: claims must cite a stored signal id or are flagged; lint for clichés/placeholders. Simulator-only in tests; 2 eval cases. |
| **Campaign approval and launch** | 1 | Launch refused without approved first email, compliance profile and explicit confirmation; members submit, admins approve. Tested in the journey. |
| **Sending (dispatcher)** | 5 — **defective** | `campaigns.dispatch_due`. Guards (suppression, window, daily limits, quota, demo-on-real-transport) are correct, but the transaction design is unsafe — see Blocker B1. Daily-limit and quota paths have no tests. |
| **Deliverability** | 5 | RFC 8058 List-Unsubscribe headers, postal address footer, DNS checker for SPF/DKIM/DMARC. No warm-up, no mailbox rotation, no bounce-rate auto-pause. Sender domains are now registered and verified per workspace (B3, see Phase 1 progress; mock-tested, not yet live-verified). |
| **Per-workspace sending domains** | 2 | `services/sending_identity.py`, `integrations/email/domains.py`, `routes/sending_domains.py`. Resend Domains API and SES v2 identities; send-time authorisation in the dispatcher and manual replies. 35 tests (`test_sending_domains.py`) against mocked Resend HTTP and botocore-stubbed SES. **Never run against a live provider.** |
| **Suppression** | 1 | `services/compliance.suppress` cancels pending messages and enrollments; one-click unsubscribe and bounce/complaint webhooks tested (Resend). Per-workspace only; no domain-level suppression. |
| **Delivery webhooks** | Resend 2, SES 3 | Resend: Svix verified, tested. SES: SNS signature verified but **TopicArn not checked**, and any topic's SubscriptionConfirmation is auto-confirmed (Blocker B4). No SES test. |
| **Inbound replies (webhook)** | 2 | HMAC + timestamp verified, tested. |
| **Inbound replies (IMAP)** | 3 — **defective** | Untested against a real server. **Bugs:** first poll starts at UID 0 and ingests the whole mailbox; every email (newsletters, personal mail) becomes a Reply and is sent to the AI classifier (cost + noise). Host/port are user-controlled with no address check: SSRF (Blocker B2). No UIDVALIDITY handling. |
| **Reply classification** | 2 | Deterministic unsubscribe/auto-reply rules tested; AI classifier simulator accuracy ≈0.62, live accuracy unmeasured. Replies whose classification task crashes stay unclassified forever (no sweeper). |
| **Auto-response policy** | 1 | Off by default, category allowlist + confidence threshold, sensitive categories blocked; tested. |
| **Calendar integration / meeting booking** | 4 | Not built. PRD lists a built-in calendar as out of scope; meeting date/link are typed in by hand on the opportunity. |
| **CRM / pipeline** | 2 | Opportunities, stages, notes, tasks; tenant-checked references. No tests for pipeline routes. No external CRM sync (HubSpot/Salesforce). |
| **Analytics** | 5 | Measured vs simulated separation is real. **Inflated metric:** an AI-classified `meeting_requested` reply creates an opportunity at stage `meeting_scheduled`, which is counted as a measured "meeting booked". `campaign_table` bounce counts don't exclude simulated events. |
| **Stripe billing** | 2 (mock-tested) | Checkout, portal, webhook sync. Now tested (mocked): signature validation, duplicate delivery, upgrade/downgrade/cancel limits, failed payment → `past_due` + invoice history, out-of-order events re-synced from Stripe, usage limits, transient vs auth failures. A test-clock lifecycle harness exists (`app/live/stripe_flow.py`) but has **never run** (no test key). |
| **Usage metering / plan limits** | 5 | Per-org monthly counters; `check_quota` → `record_usage` is not atomic, so concurrent jobs can overshoot. Trial expiry enforced. No tests for limit enforcement. |
| **Multi-tenant security** | 5 | Workspace dependency on every route, 404 on foreign ids, tested. Sending identities are bound to workspaces and checked server-side before every send (B3, live verification pending). Tenants still share one provider account and its reputation (see Phase 1 review). |
| **Auth** | 5 | Argon2id, rotating refresh with reuse detection, rate limits, password reset — tested. No email verification, no 2FA/SSO. `change-password` does not revoke other sessions. System emails raise a 500 if the transport fails. |
| **Tenant admin (members, roles, audit log, export, delete)** | 2 | Implemented in Settings. No organisation/account deletion endpoint (needed for erasure of the account holder). |
| **Platform admin dashboard** (operator view of tenants, usage, failures) | 4 | Does not exist. |
| **Background worker reliability** | 5 | `acks_late`, savepoints per contact, stuck-job reconciler. But dispatcher batch rollback (B1), `reconcile_stuck` logic is dead/wrong for SES, no sweeper for unclassified replies, embedded beat (`-B`) in the compose worker. |
| **AI cost tracking** | 5 | Per-run tokens and cost recorded. **Undercounts:** prompt-cache *writes* (`cache_creation_input_tokens`, billed at 1.25× input) are ignored, and the configured model's price is used even when the server-side fallback served the request. |
| **AI evaluation** | 5 | 23 small cases, mechanical scoring, never run against the live model. Not evidence of accuracy (STATUS.md says so). |
| **Prompt-injection defences** | 1 | Delimiting, sanitising, closed schemas, post-hoc evidence checks; tested. |
| **Production deployment** | 2 | Dockerfiles and DEPLOYMENT.md exist; nothing deployed. API container runs `alembic upgrade head` on every start (races with >1 replica). CI and a CI-gated deploy workflow now exist (B7) but have **not yet run on GitHub**. |
| **Monitoring** | 2 | Sentry (API + Celery + Crons), OTel (API, worker, DB, outbound provider calls), worker heartbeat endpoint, and deduplicated threshold alerts (provider failures, task/job failures, queue backlog, stuck sends, bounce/complaint rates, AI spend/failures, DB health). Tested with mocks; **not observed deployed**. No dashboards. |

### 1.2 Security findings

| ID | Severity | Finding | Location |
|---|---|---|---|
| S1 | High | **SSRF via IMAP integration.** Any user (every signup owns an org, so is admin) can set `host`/`port` to an internal address; the connection error is echoed back, giving an internal port scanner. | `routes/integrations.py:_test`, `integrations/inbox/imap.py` |
| S2 | High | **Fixed in code (B3); live verification pending.** ~~**Sender identity not bound to tenant.**~~ `sender_email` is any address; all tenants send through the platform Resend/SES account, so tenant A can send as any domain verified for tenant B (or the platform). | `routes/workspaces.py`, `routes/campaigns.py`, `services/campaigns.build_outbound` |
| S3 | Medium | **SES/SNS topic not pinned.** Signature proves "AWS sent it", not "our topic sent it". Any AWS account can subscribe our endpoint (auto-confirmed) and post bounce/complaint notifications. | `routes/webhooks.py:ses_webhook` |
| S4 | Low | Negative `limit` on `/workspace/audit-log` and `/research` reaches SQL → 500. | `routes/workspaces.py`, `routes/leads.py` |
| S5 | Low | No email verification: someone can register with another person's address (invites are still token-gated). | `services/accounts.py` |
| S6 | Low | `change-password` keeps other refresh-token families alive. | `services/accounts.change_password` |
| S7 | Low | Unbounded module-level robots.txt cache in long-lived workers. | `integrations/fetcher.py` |

### 1.3 Broken or risky workflows

* **Duplicate sends (B1).** `dispatch_due` locks up to 100 enrollments, sends each one, and commits once at the end. `sending` is only flushed, never committed. Consequences:
  * a worker crash after N sends rolls back all N: the next run sends them again (Resend dedups for 24 h via the idempotency key; **SES does not**);
  * any non-`TransportError` exception (e.g. a Resend 2xx without `id`, a DB error) aborts the batch, and because the cause usually persists, **the same emails are re-sent every minute**;
  * `reconcile_stuck` can never see a `sending` row, and if it could, it checks `m.transport`, which is only set after success, so it would release SES messages for re-send.
* **IMAP ingests the entire mailbox** (see 1.1), producing AI cost and inbox noise on day one.
* **Meeting metric inflation** (see 1.1).
* **Unclassified replies are orphaned** if the Celery task fails for a reason other than `ConnectionError`.

### 1.4 Unconnected UI / mocked elements

The frontend calls only endpoints that exist; no dead buttons or hard-coded dashboard numbers were found. Simulated
and demo data are badged. Mocked surfaces are intentional and dev-only: AI simulator, demo lead provider, dev email
sink, `/inbox/simulate` (404 outside development).

---

## 2. README accuracy report

| README claim | Verdict | Note |
|---|---|---|
| "Claude reads your website and drafts a business profile, which you edit and approve" | Accurate | Live model unproven. |
| "Leads come from a licensed data provider (Apollo). Leads are never invented, and guessed emails are never shown as verified or sent to" | Accurate in code; **unproven live** | Apollo filter mapping has bugs (countries, keywords). |
| "every signal carries a quote checked against its source page" | **Partly inaccurate** | For search results the quote is checked against the search snippet, not the page. |
| "Each score is split into provider data, verified evidence and AI assessment" | Accurate | |
| "Emails are personalised and cite the evidence they use" | Accurate | Uncited claims are flagged, not blocked; the human approves. |
| "A person approves the first campaign. Suppression lists, an unsubscribe in every email and daily limits are enforced" | Accurate | But the dispatcher can duplicate sends (B1). |
| "Opt-outs are detected by rules; uncertain or sensitive replies go to a human and are never auto-sent" | Accurate | |
| "analytics that keep measured numbers apart from estimates and simulated activity" | **Partly inaccurate** | "Meetings booked" counts AI-inferred meeting requests as measured. |
| "Billing through Stripe" | Overstated | Written, never run against Stripe test mode. |
| Stack table (OTel, Sentry, Langfuse) | Accurate but optional | All are no-ops unless configured. |
| Quick start / test commands | Accurate | Verified backend and frontend suites pass. |
| Docs table | Accurate | STATUS.md is the most honest document in the repo and should be linked from the top of the README. |

The README does not mention calendar booking or a platform admin dashboard, so it does not over-claim those.

---

## 3. Missing functionality (prioritised)

1. ~~Per-tenant sending-domain verification~~ — built (B3); live provider verification and a cross-tenant send test still outstanding.
2. Live-provider verification of Apollo, Resend/SES, Stripe, IMAP, Anthropic (sandbox runs, recorded). Harness
   built (B6); needs credentials.
3. ~~CI pipeline~~ — built (B7); first GitHub run outstanding.
4. Bounce/complaint-rate circuit breaker that pauses campaigns automatically.
5. Platform operator admin view (tenants, usage, failed jobs, stuck messages, agent spend).
6. ~~Alerting on send failures, queue depth, job failure rate~~ — built (B7). Webhook signature-failure alerting
   is still missing (failures are logged and return 4xx, but not counted).
7. Sweeper for replies left unclassified.
8. Independent email verification (MX + verifier API) before first send.
9. Account / organisation deletion (data-subject erasure for the account holder).
10. Email verification at signup; 2FA.
11. Calendar integration (Google/Microsoft booking links, meeting webhooks) — currently out of scope by PRD.
12. External CRM sync; CSV export of contacts.

## 4. Critical production blockers

| ID | Blocker |
|---|---|
| B1 | Dispatcher can send duplicate emails (batch-level transaction; see 1.3). |
| B2 | SSRF through the IMAP integration (S1). |
| B3 | Unverified, cross-tenant sender identities on a shared sending account (S2). **Implemented and mock-tested; stays open until live domain verification and cross-tenant send tests pass (Phase 1 progress).** |
| B4 | SES webhook accepts any SNS topic (S3). |
| B5 | IMAP first poll ingests and AI-classifies the whole mailbox. |
| B6 | No integration has been exercised against a live provider; no live-model eval run. **Harness built and error paths verified live; stays open until every provider's success path passes with real credentials (section 6).** |
| B7 | No CI; no alerting. **Implemented and verified locally; stays open until CI has run green on GitHub and an alert has been delivered from a deployed environment (section 6).** |

## 5. Phased remediation plan

**Phase 0 — data integrity and security (code changes, this branch)**
B1 dispatcher per-enrollment transactions with a committed `sending` state; B2 IMAP host/port validation;
B4 SES topic pinning; B5 IMAP cursor initialisation and unmatched-mail filtering; AI cost to include cache writes;
meeting metric fix; Apollo country mapping; input validation (negative limits, scoring weights). Tests for each.

### Phase 0 progress (branch `audit/phase0-fixes`)

| Item | Status | Verification |
|---|---|---|
| B1 dispatcher duplicate sends | Fixed: per-enrollment transactions, `sending` committed before the provider call with a 15-min lease, unexpected errors isolated; reconciler retries only idempotent transports (Resend, dev sink) and fails SES sends for a human to check | `tests/test_dispatch_reliability.py` (both duplicate-send tests fail on the old code) |
| B2 IMAP SSRF | Fixed: public addresses only, port 993 only, connection pinned to the validated IP (SNI/cert still use the hostname); errors no longer echo socket details | `tests/test_inbox_safety.py`; live check against imap.gmail.com reached login |
| B4 SES topic pinning | Fixed: `SES_SNS_TOPIC_ARN` required (and enforced in production); other topics rejected before confirmation or processing; malformed bodies → 400 | real-RSA signed SNS tests in `test_webhooks_and_agents.py` |
| B5 IMAP history import | Fixed: cursor starts at the newest UID on connect/first poll; mail matching no sent email and no known contact is ignored | `tests/test_inbox_safety.py` |
| Resolver picked IPv6 on IPv4-only hosts (found during B2) | Fixed: prefer IPv4. Affected website fetching too, for sites whose IPv4 sorts after their IPv6 | unit test + live reproduction |
| AI cost undercount | Fixed: cache writes (1.25× input) included; priced at the served model | `test_agent_cost_counts_cache_reads_and_writes_at_served_model_rates` |
| Meeting metric inflation | Fixed: AI meeting requests open at stage `new` with `meeting_status=requested`; pipeline card shows "Meeting requested — not booked yet"; simulated bounces excluded from campaign table | journey test updated |
| Apollo country filter | Fixed: ISO codes sent as Apollo location names. Keyword strategy still needs a live sandbox check | Apollo adapter test |
| Input validation (negative limits, scoring weights) | Fixed | `test_scoring_weights_and_list_limits_are_validated` |

Still open from Phase 0: none. Open blockers: **B3** (built; live verification outstanding), **B6**, **B7**.

**Phase 1 — tenant sending identity (decided: per-workspace verified sending domains)**
A platform-wide allowlist was rejected: it would let every tenant send as every other tenant's domain.

### Phase 1 progress (B3)

| Requirement | Implementation | Verification (mocked providers only) |
|---|---|---|
| Each workspace registers its own domains | `POST /sending-domains` (admins). `sending_domains.domain` is globally unique; at most 10 per workspace; free-mail domains refused | `test_dev_sink_registration…`, `test_invalid_or_unownable_domains_rejected` |
| Resend and SES integration | `ResendDomains` (create / get / verify / delete) and `SESDomains` (Easy DKIM identity + custom MAIL FROM `bounce.<domain>`). The identity provider always matches `EMAIL_TRANSPORT` | respx-mocked Resend; botocore `Stubber` for SES, which validates request/response shapes against the AWS model |
| DNS instructions (SPF, DKIM, DMARC) | Records from the provider, plus DMARC guidance with a live lookup of `_dmarc.<org domain>`. Shown with copy buttons in Settings → Workspace | `test_resend_register_refresh…`, `test_ses_create_maps_dkim_and_mail_from_records` |
| Persist provider id, status, timestamps, owner | `sending_domains` table (migration `0002`): `workspace_id`, `provider`, `provider_identity_id`, `status`, `provider_status`, `dns_records`, `verified_at`, `last_checked_at`, `suspended_at`, `created_by`. Provider id is never returned by the API | migration up/down + `alembic check` clean |
| Validate every From address server-side, immediately before sending | `authorize_sender` reads the DB row on every send (dispatcher, manual reply). Exact domain match only; must be `verified`, not suspended, verified with the transport that is sending, and a simulated (dev sink) verification never passes a real transport. Blocked sends are deferred, not failed: the message stays `approved` | `test_unusable_domain_blocks_send` (5 cases), `test_exact_domain_match_only`, `test_suspension_takes_effect_mid_campaign…`, `test_dns_removed_after_verification_blocks_sending` |
| Block unverified / suspended / foreign domains | As above; sender settings on workspace and campaign also require a domain registered to the workspace (403 otherwise); launch readiness lists the gap | `test_other_workspace_cannot_see_use_or_claim_a_domain`, `test_launch_blocked_until_domain_verified` |
| Tenant isolation | Every route resolves the domain through the caller's workspace (404 otherwise). A domain that is a parent or subdomain of another workspace's domain is refused (SES lets subdomains inherit a parent's verification). The platform's own domain (`MESSAGE_ID_DOMAIN`, its parent, `RESERVED_SENDING_DOMAINS`) is reserved. SES verification also requires the identity's own DKIM to pass. Conflict messages don't reveal the owner | `test_other_workspace…`, `test_subdomain_or_parent_of_another_workspaces_domain_is_refused`, `test_platform_domain_and_relatives_are_reserved`, `test_ses_inherited_verification_without_own_dkim_is_not_verified` |
| Squatting | Never-verified claims expire after 72 h and can then be taken over (provider identity deleted first). A domain that was once verified stays with its workspace even if it later fails | `test_stale_unverified_claim…`, `test_previously_verified_domain_that_failed_is_not_taken_over` |
| Refresh and removal | `POST /{id}/refresh` (asks Resend to re-check); background task every 10 min checks pending domains and re-checks verified ones every 6 h. Removal deletes the provider identity first and keeps the row if that fails, so no orphaned verified identity is left in the shared account. Workspace deletion does the same | `test_remove_deletes_provider_identity…`, `test_background_refresh…`, `test_workspace_deletion_removes_provider_identities` |
| Suspension | Operator-only: `python -m app.cli domains suspend <domain> --reason …` / `unsuspend`. A customer refresh cannot lift it | `test_operator_cli_suspends_and_unsuspends_with_audit` |
| Provider failures and delays | Timeouts, 429 and 5xx never change stored status (`last_error` set, retried). A failed registration leaves no claim. SES `AlreadyExists` is refused, never adopted | `test_provider_outage_never_changes_status`, `test_registration_provider_failure_leaves_no_claim`, `test_ses_never_adopts…`, `test_ses_throttling…` |
| Audit log | `sending_domain.registered / status_changed / refreshed / removed / suspended / unsuspended / claim_expired`, with organisation, workspace and actor (none for background or operator actions) | asserted in the tests above |
| Duplicate-send protections unchanged | The check runs before the `sending` state is committed; B1 tests still pass | `test_dispatch_reliability.py` |
| Dev sink and simulated flows | Registration under `dev_sink` is verified immediately with `simulated=true`; the full simulated journey still runs | `test_end_to_end.py` |

**Still requires live provider verification before B3 can be closed:**

1. Resend: register a real domain with a full-access key, publish the records, confirm `verified`, send; remove it
   and confirm Resend deleted it. Confirm what Resend returns for a domain that already exists in the account (the
   adapter maps 403 to "API key rejected", which may be misleading).
2. SES: same cycle in a sandbox and a production-access account. Confirm `VerificationStatus` /
   `VerifiedForSendingStatus` / `DkimAttributes.Status` behave as mapped, and specifically that a subdomain of a
   verified domain reports `VerifiedForSendingStatus=true` with its own DKIM not `SUCCESS` (the inheritance case
   the DKIM requirement guards against).
3. Cross-tenant send test on the live stack: workspace A verifies `a.example`; workspace B (forced `sender_email`
   of `x@a.example` written straight to the DB) must send nothing, and the provider must show no attempt.
4. DNS removal: delete a verified domain's DKIM record and confirm the 6-hourly re-check moves it to `failed`
   and stops sends (provider re-check timing is outside our control).
5. IAM: SES needs `ses:CreateEmailIdentity`, `ses:GetEmailIdentity`, `ses:DeleteEmailIdentity`,
   `ses:PutEmailIdentityMailFromAttributes`, `ses:SendRawEmail` (and `ses:SendEmail`). Confirm with a least-privilege role.

### Shared provider account: is it enough?

With B3, isolation of **who may send as which domain** is enforced by our code, not by the provider. In one shared
Resend or SES account the provider will accept any From on any verified domain in the account, so a bug in
`authorize_sender` or a compromised API key would bypass it. What a shared account does **not** isolate:

* **Reputation and enforcement.** Bounce and complaint rates are measured per account. One tenant's bad list can
  put the SES account under review or pause sending, or get the Resend account suspended, for every tenant.
* **Suppression.** The SES account-level suppression list is shared: a hard bounce or complaint for tenant A
  silently suppresses that recipient for tenant B. (Our own suppression list is per workspace.)
* **Quota.** Sending rate and daily quota are shared; one tenant's volume can throttle the others.
* **Plan limits.** Resend plans cap the number of domains per account; check the cap fits your expected tenant count.

**Recommendation.** A shared account is acceptable for a **closed beta with a small number of vetted customers**,
provided that before opening self-serve sign-up you add automatic per-domain pause on bounce/complaint thresholds
(Phase 3 item, now urgent because it protects every tenant), alerting on account-level reputation metrics, and a
per-tenant SES configuration set (or message tags) so rates can be measured per tenant. For self-serve GA, move to
provider-level isolation: SES per-tenant isolation (check the current SES tenant-management features and their
limits) or a separate AWS account per larger customer, or let customers connect their own Resend/SES credentials
(stored encrypted via the existing integrations mechanism). Keep the app-level `authorize_sender` check either way.

**Phase 2 — live verification**
Sandbox runs for Apollo, Resend, SES, Stripe test mode, Gmail/M365 IMAP; `python -m evals.run --strict` against
the live model; record results in STATUS.md. Fix the Apollo keyword strategy using real responses.

**Phase 3 — operations**
CI workflow; Sentry alerts; metrics for sends/bounces/queue depth; reply-classification sweeper; bounce-rate auto-pause;
run migrations as a release step instead of on container start; separate beat process in compose.

**Phase 4 — product gaps**
Platform admin view, email verification at signup, account deletion, independent email verification, calendar
integration, CRM sync.

---

## 6. B6 / B7 progress (2026-12-02)

Status is kept in four separate columns. **Live tested** means a real request to the real provider succeeded;
error-path-only runs don't count. **Production verified** means observed in the production deployment.

### B6 — live integration testing

| Item | Implemented | Automated tests | Live tested | Production verified |
|---|---|---|---|---|
| Live harness (`python -m app.live`, evidence in `docs/live-results/`, secrets redacted, `--spend` gate, test-mode-only Stripe, no unsolicited email) | Yes | Pass (`test_live_harness.py`, dev sink) | n/a | n/a |
| Anthropic | Yes | Pass | **No** (401 + timeout mapping verified live) | No |
| Apollo | Yes | Pass | **No** (401 + timeout verified live) | No |
| Resend (send, webhooks, domains) | Yes | Pass | **No** (401 → `auth`, timeout verified live) | No |
| SES (send, SNS, domains, IAM policy) | Yes | Pass | **No** (invalid credentials → `auth`, timeout verified live) | No |
| Stripe (checkout, lifecycle, webhooks) | Yes | Pass | **No** (401 verified live) | No |
| Search (Brave/Tavily) | Yes | Pass | **No** (Brave invalid key verified live) | No |
| Rate limits, retries, outages | Yes | Pass (`test_provider_failure_modes.py`, 27 tests) | Not provoked by design | No |
| B3 domain checklist incl. cross-tenant send | Yes (harness) | Pass (dev sink) | **No** | No |

Defect found by the live run and fixed: Brave answers an invalid key with **422** `SUBSCRIPTION_TOKEN_INVALID`
(`meta.component: authentication`), which our status-code mapping called a bad request, so a revoked platform key
would never have paged anyone. Now classified as `auth`; verified against the real API and pinned by a test.

Changes in this pass: Resend errors are classified by error `name`, not status (Resend uses 403 for both a bad key
and "domain already registered"), so a duplicate domain returns 409 `domain_unavailable` and a platform key problem
returns a neutral `provider_misconfigured` to the customer; SES auth errors and account-level sending pauses are
distinguished; Apollo retries 502/503/504 as well as 429 and caps `retry-after` at 30 s; Stripe calls retry network
errors, use an idempotency key for customer creation, accept the 2025+ invoice payload shape and re-fetch the
subscription on `subscription.*` events (Stripe doesn't guarantee order).

### B7 — CI/CD and monitoring

| Item | Implemented | Automated tests / local run | Run for real | Production verified |
|---|---|---|---|---|
| CI: backend lint + tests (Postgres/Redis services) | Yes | Commands pass locally | **Not run on GitHub** | n/a |
| CI: migration validation (single head, models = migrations, down/up) | Yes | Pass (`test_migrations.py`) | Not run on GitHub | n/a |
| CI: frontend typecheck, lint, unit, build | Yes | Pass locally | Not run on GitHub | n/a |
| CI: Docker builds + production config guard | Yes | Both images build locally; production image refuses to boot without SECRET_KEY | Not run on GitHub | n/a |
| CI: pip-audit, npm audit | Yes | Pass locally (0 vulnerabilities) | Not run on GitHub | n/a |
| CI: gitleaks | Yes | **Not run** (local binary download was not permitted) | Not run on GitHub | n/a |
| Deploy gate (`ci-gate` branch protection, Railway Wait for CI, Vercel deploy after CI) | Yes | n/a | Not run; needs secrets + settings | No |
| Sentry (API, Celery, Crons, header scrubbing) | Yes | Pass (scrubbing) | No DSN | No |
| OpenTelemetry (API, Celery, DB, httpx, botocore) | Yes | Pass (DB spans) | No collector | No |
| Alerts (provider, task, queue, jobs, stuck sends, bounce/complaint, AI, DB) | Yes | Pass (`test_billing_and_monitoring.py`, `test_observability.py`) | No webhook configured | No |
| Health checks (`/healthz`, `/readyz` + pool stats, `/healthz/worker`) | Yes | Pass | Local only | No |

Defect found and fixed: the OpenTelemetry SQLAlchemy instrumentor declares support only up to SQLAlchemy < 2.1;
with 2.1.9 installed it logged a warning and instrumented nothing, so **database spans were silently missing**.
Now instrumented with the dependency check skipped (plus `greenlet`, which SQLAlchemy 2.1 no longer installs and
the instrumentor needs), and a test asserts DB spans are emitted.

### What closes B6 and B7

1. Test credentials for each provider in `backend/.env` (Anthropic, Apollo, Resend full-access, AWS role with
   `deploy/aws/ses-iam-policy.json` only, Stripe `sk_test_` + two prices, Brave or Tavily), then
   `python -m app.live --spend` with every success-path check `passed`.
2. The B3 domain checklist (STATUS.md) for the chosen email provider, including cross-tenant and bounce/complaint.
3. `python -m app.live stripe` (lifecycle) plus one hosted Checkout in a browser.
4. Push the branch; every CI job green on GitHub, including gitleaks.
5. Branch protection on `ci-gate`, Railway Wait for CI, Vercel secrets; one alert delivered from staging.
6. Still not covered by any automated check: Playwright e2e in CI, IMAP live, live-model evals, load testing.

