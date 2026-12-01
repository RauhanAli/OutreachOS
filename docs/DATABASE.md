# OutreachOS — Database

PostgreSQL 16 (Neon in production), SQLAlchemy 2.0 models in `backend/app/models/`, migrations with Alembic in
`backend/alembic/versions/`. 33 tables. All primary keys are UUIDv4; timestamps are `timestamptz` in UTC.

## Tenancy rules

```
organizations ──< memberships >── users
      │
      ├──< workspaces ──< (every business table, via workspace_id)
      ├── subscriptions, invoices, usage_records      (billing is per organization)
      └──< invitations, audit_logs
```

- Every business table carries a non-null, indexed `workspace_id` (the `WorkspaceScoped` mixin in `models/base.py`).
- Uniqueness is always scoped by workspace, e.g. `companies(workspace_id, domain)` and
  `suppression_entries(workspace_id, email)`. The same company or person can exist in two workspaces without leaking.
- The API never accepts a workspace id in a request body. It resolves `X-Workspace-Id` against the caller's
  membership (`api/deps.py`), and every query filters on `ctx.workspace_id`. A foreign workspace or record returns
  404, the same as a missing one. `tests/test_auth_and_tenancy.py` checks this route by route.

## Tables by domain

### Identity & access — `models/identity.py`
| Table | Purpose | Notable constraints |
|---|---|---|
| `users` | Login identity. Argon2id `password_hash`. | unique `email` (normalised lower-case) |
| `organizations` | Billing entity. | unique `stripe_customer_id` |
| `memberships` | User ↔ organization with `role` (`owner/admin/member/viewer`). | unique `(organization_id, user_id)` |
| `workspaces` | Data boundary. `settings` JSONB holds sender identity, postal address, limits, scoring weights, reply-automation policy. `first_campaign_approved_at` records the first-campaign human approval. | |
| `invitations` | Pending invites. Only a SHA-256 hash of the token is stored. | unique `token_hash` |
| `refresh_tokens` | Hashed rotating refresh tokens. `family_id` lets reuse of a rotated token revoke the whole family. | unique `token_hash` |
| `password_reset_tokens` | Hashed single-use reset tokens. | unique `token_hash` |

### Business intelligence — `models/business.py`
| Table | Purpose |
|---|---|
| `business_profiles` | One per workspace (unique `workspace_id`). User inputs, AI-extracted fields, `sources` read, `status` (`draft → analyzing → ready → approved` / `failed`), `simulated`, approval stamp. |
| `icps` | Ideal customer profiles: industries, sizes, countries, titles, seniorities, keywords, personas, pains, buying signals, `status` (`draft/approved/archived`), `generated_by_ai`, `simulated`, `confidence`, `rationale`. |

### Leads & research — `models/leads.py`
| Table | Purpose | Notable constraints |
|---|---|---|
| `discovery_runs` | One provider search: filters, counts (found/created/duplicates), `is_demo`. | |
| `companies` | Firmographics + `provenance` (JSONB list: provider, ref, fetched_at, fields) + `is_demo`. | unique `(workspace_id, domain)` |
| `contacts` | Person + `email_status` (`verified/unverified/guessed/unavailable/invalid/demo`, as reported by the provider), lead `status`, `latest_score`, `source_provider`, `provenance`, `is_demo`. | partial unique `(workspace_id, email)` where email is not null (emails are lower-cased on ingest); partial unique `(workspace_id, source_provider, source_ref)` |
| `company_research` | Research run: summary, `signals` (each with verified quote + source URL), `need_hypotheses` (each citing signal ids), `sources`, `confidence`, `discarded_signals` count, `simulated`. | |
| `lead_scores` | Score history: `score`, `status`, `breakdown` (criterion, points, max, **basis**: `provider_data / verified_evidence / ai_assessment`, detail), `evidence`, `missing_information`, `scoring_version`. | |

### Campaigns & email — `models/campaigns.py`
| Table | Purpose | Notable constraints |
|---|---|---|
| `campaigns` | Settings (style, sender, daily limit, timezone, window, days, stop-on-reply), `status` (`draft/pending_approval/active/paused/completed/archived`). | |
| `sequence_steps` | Steps with `delay_days` and `angle`. | unique `(campaign_id, step_number)` |
| `enrollments` | Contact in a campaign: `status`, `current_step`, `next_send_at`. | unique `(campaign_id, contact_id)` |
| `email_messages` | Every outbound email. `status` lifecycle `draft → pending_approval → approved → sending → sent → delivered / bounced / complained / failed` (or `rejected / cancelled`), `personalization` (claims with signal id, quote, source), `quality_flags`, `simulated`, `transport`, `provider_message_id`. | unique `idempotency_key`, unique `message_id_header` |
| `email_events` | Delivery events from webhooks or the dev sink (`sent/delivered/bounced/complained/failed`), `simulated`. | |
| `suppression_entries` | Never-email list. `reason`: `unsubscribe/bounce/complaint/manual/erasure`. Entries are never deleted. | unique `(workspace_id, email)` |

### Inbox & CRM — `models/inbox.py`, `models/crm.py`
| Table | Purpose | Notable constraints |
|---|---|---|
| `conversations` | Thread per contact per campaign. | unique `(workspace_id, contact_id, campaign_id)` |
| `replies` | Inbound email + classification (`category`, `confidence`, `classification_basis` = `rule/ai/human`), `suggested_response`, `response_status`, `requires_review` + `review_reason`, `simulated`, `source` (`imap/webhook/simulated`). | unique `(workspace_id, provider_message_id)`, which makes ingestion idempotent |
| `opportunities` | Pipeline deals: `stage` (`new/qualified/meeting_scheduled/proposal/won/lost`), value, meeting fields. | |
| `notes`, `tasks` | Attached to a contact and/or opportunity. | |

### Platform — `models/system.py`
| Table | Purpose | Notable constraints |
|---|---|---|
| `jobs` | Background job status for the UI (`queued/running/succeeded/failed`, progress/total, result, error). | |
| `agent_runs` | One row per AI call: agent, prompt version, model, status, `simulated`, tokens (incl. cache reads), `cost_usd`, `latency_ms`, attempts, request id. Written in its own session, so it survives a caller's rollback. | |
| `integrations` | Per-workspace provider config. `secret_encrypted` is Fernet ciphertext and is never returned by the API. `cursor` holds the IMAP UID. | unique `(workspace_id, provider)` |
| `usage_records` | Metered usage per organization and period (`YYYY-MM`) for plan limits. | |
| `subscriptions`, `invoices` | Stripe mirror, updated only by verified webhooks. | unique Stripe ids; one subscription per org |
| `webhook_events` | Processed webhook ids, for idempotency. | unique `(provider, event_id)` |
| `audit_logs` | Security-relevant actions (who, what, entity, metadata, IP). Never contains secrets. | |

## Data honesty columns

These flags are what keep simulated, demo or uncertain data from being presented as fact:

| Column | Meaning | Effect |
|---|---|---|
| `is_demo` (companies, contacts, discovery_runs) | Fictional fixture on a reserved `.example` domain | Badged "Demo"; never sent through a real transport; excluded from measured analytics |
| `simulated` (profiles, ICPs, research, messages, events, replies, agent_runs) | Produced by the dev simulator or dev email sink | Badged "Simulated"; excluded from measured analytics |
| `email_status` | Provider-reported deliverability | `guessed` is never shown as verified and never sent to |
| `lead_scores.breakdown[].basis` | Where each scoring criterion's evidence came from | UI separates facts from AI judgement |
| `replies.classification_basis` | `rule` (deterministic), `ai` or `human` | Rule-based opt-outs are acted on immediately; AI output is policy-gated |

## Migrations

```bash
cd backend
alembic upgrade head                                     # apply
alembic revision --autogenerate -m "add x"               # create (then review the generated file)
alembic check                                            # fails if models and migrations have drifted
```

The API container runs `alembic upgrade head` on start. With several API replicas, run migrations as a
release or pre-deploy step instead (see DEPLOYMENT.md). Write migrations to be backwards compatible
(add → backfill → switch → drop), so old and new code can run side by side during a deploy.

## Data rights

- **Erase a person** (`DELETE /contacts/{id}`, admin): deletes the contact, their messages, replies, notes, tasks and
  scores, and keeps their address on the suppression list with reason `erasure`, so they are never contacted again.
- **Export a workspace** (`GET /workspace/export`, admin): JSON of all business data, excluding secrets.
- **Delete a workspace** (`POST /workspace/delete`, owner, requires typing the name): cascades all workspace data.
