"""Production monitoring: failure counters, heartbeats and threshold alerts.

Design goals: every alert names something a person can act on, carries the numbers that triggered it and a
runbook line, and fires at most once per cooldown window (`ALERT_COOLDOWN_MINUTES`), so a sustained problem
produces one notification rather than one a minute.

- Counters live in Redis (hourly buckets, 2 h TTL). Recording a failure never raises: monitoring must not break
  the code path it observes, so Redis errors are swallowed.
- `evaluate()` reads counters and the database and returns `Alert`s; `run_checks()` (Celery beat, every 5 min)
  delivers new ones to the log, Sentry (one issue per alert key) and `ALERT_WEBHOOK_URL` (Slack-compatible).
- Heartbeats: the monitor task stamps `worker` (proves beat scheduled it and a worker ran it). `/healthz/worker`
  returns 503 when that stamp is stale; point an external uptime check at it, since a dead worker can't alert on
  itself.
"""

import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import httpx
import redis
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.logging import log

_HOUR = 3600
# Provider failure kinds that page someone. `transient` is only alerted on volume; `tenant` (e.g. a customer's own
# IMAP password) is never a platform alert.
ACTIONABLE_KINDS = {"auth", "rejected", "duplicate", "config"}


def _redis():
    from app.core.ratelimit import get_redis

    return get_redis()


def _bucket(now: float | None = None) -> int:
    return int((now or time.time()) // _HOUR)


def _incr(key: str) -> None:
    try:
        pipe = _redis().pipeline()
        pipe.incr(key)
        pipe.expire(key, 2 * _HOUR + 60)
        pipe.execute()
    except redis.RedisError:
        pass


def record_provider_failure(provider: str, operation: str, kind: str) -> None:
    """Count a failed call to an external provider. `kind`: auth | transient | rejected | duplicate | config |
    tenant | not_found."""
    log.warning("provider_failure", provider=provider, operation=operation, kind=kind)
    _incr(f"mon:pf:{_bucket()}:{provider}:{operation}:{kind}")


def record_task_failure(task: str) -> None:
    _incr(f"mon:tf:{_bucket()}:{task}")


def heartbeat(name: str) -> None:
    try:
        _redis().set(f"mon:hb:{name}", str(time.time()), ex=24 * _HOUR)
    except redis.RedisError:
        pass


def heartbeat_age(name: str) -> float | None:
    """Seconds since the last heartbeat, or None if never seen (or Redis is down)."""
    try:
        v = _redis().get(f"mon:hb:{name}")
    except redis.RedisError:
        return None
    return None if v is None else max(0.0, time.time() - float(v))


def _counts(prefix: str) -> dict[str, int]:
    """Sum of the current and previous hourly bucket for every key under `prefix` (≈ last 60–120 min)."""
    out: dict[str, int] = {}
    try:
        r = _redis()
        for b in (_bucket(), _bucket() - 1):
            for key in r.scan_iter(f"{prefix}:{b}:*", count=500):
                k = key.decode() if isinstance(key, bytes) else key
                suffix = k.split(":", 3)[3]
                out[suffix] = out.get(suffix, 0) + int(r.get(k) or 0)
    except redis.RedisError:
        pass
    return out


@dataclass
class Alert:
    key: str  # stable identity for dedup, e.g. "bounce_rate:<workspace>"
    severity: str  # warning | critical
    summary: str
    runbook: str
    details: dict = field(default_factory=dict)


# --- Rules ---------------------------------------------------------------------------------------------------

def _provider_alerts() -> list[Alert]:
    alerts = []
    totals: dict[tuple[str, str], int] = {}
    for suffix, n in _counts("mon:pf").items():
        provider, operation, kind = suffix.split(":", 2)
        totals[(provider, kind)] = totals.get((provider, kind), 0) + n
        if kind in ACTIONABLE_KINDS and n >= settings.alert_provider_error_threshold:
            sev = "critical" if kind == "auth" else "warning"
            alerts.append(Alert(
                f"provider:{provider}:{operation}:{kind}", sev,
                f"{provider} {operation}: {n} '{kind}' failures in the last 1–2 h",
                "auth: check the platform API key/IAM policy for this provider (rotated or revoked?). "
                "rejected/duplicate: read the provider_failure logs for the request that is being refused.",
                {"provider": provider, "operation": operation, "kind": kind, "count": n}))
    for (provider, kind), n in totals.items():
        if kind == "transient" and n >= settings.alert_provider_transient_threshold:
            alerts.append(Alert(
                f"provider:{provider}:transient", "warning",
                f"{provider}: {n} timeouts/5xx/429 in the last 1–2 h",
                "Check the provider's status page. Sends and domain checks retry automatically; act if it persists "
                "or if queues back up.", {"provider": provider, "count": n}))
    return alerts


def _task_alerts() -> list[Alert]:
    return [Alert(f"task:{task}", "warning", f"Celery task {task} failed {n} times in the last 1–2 h",
                  "Open the task's errors in Sentry (Celery integration) or search logs for task_failed.",
                  {"task": task, "count": n})
            for task, n in _counts("mon:tf").items() if n >= settings.alert_task_failure_threshold]


def _queue_alerts() -> list[Alert]:
    """Celery's Redis broker keeps pending tasks in a list named after the queue. A dead worker is caught by the
    heartbeat; this catches a live worker that can't keep up (too little concurrency, a slow provider, a task loop)."""
    try:
        depth = int(_redis().llen("celery"))
    except redis.RedisError:
        return []
    if depth < settings.alert_queue_backlog:
        return []
    return [Alert("queue_backlog", "warning", f"{depth} Celery tasks are waiting in the queue",
                  "Workers are alive but behind. Check task_failed/task_retry logs for a retry loop, then add worker "
                  "replicas or concurrency. Sends are rate-limited per mailbox, so a backlog delays campaigns.",
                  {"depth": depth})]


def _job_alerts(db: Session, now: datetime) -> list[Alert]:
    from app.models import EmailMessage, Job

    alerts = []
    failed = db.execute(select(Job.kind, func.count()).where(Job.status == "failed", Job.finished_at >= now - timedelta(hours=1))
                        .group_by(Job.kind)).all()
    for kind, n in failed:
        if n >= settings.alert_job_failure_threshold:
            alerts.append(Alert(f"jobs_failed:{kind}", "warning", f"{n} '{kind}' jobs failed in the last hour",
                                "Look at jobs.error for the common cause (provider outage, AI failure, bad input).",
                                {"kind": kind, "count": n}))
    stuck = db.scalar(select(func.count()).select_from(EmailMessage).where(
        EmailMessage.status == "sending", EmailMessage.updated_at < now - timedelta(hours=1))) or 0
    if stuck:
        alerts.append(Alert("messages_stuck_sending", "critical",
                            f"{stuck} emails have been in 'sending' for over an hour",
                            "reconcile_stuck should resolve these within 30 min; if it hasn't, beat or the worker is "
                            "down, or the reconciler is failing. Check /healthz/worker and task_failed logs.",
                            {"count": stuck}))
    return alerts


def _deliverability_alerts(db: Session, now: datetime) -> list[Alert]:
    """Bounce and complaint rates per workspace over 7 days (real sends only). Thresholds follow mailbox-provider
    guidance: complaints above 0.3% risk blocking at Gmail/Yahoo; hard bounces above ~5% risk provider review."""
    from app.models import EmailEvent, EmailMessage, Workspace

    since = now - timedelta(days=7)
    sent = dict(db.execute(select(EmailMessage.workspace_id, func.count()).where(
        EmailMessage.sent_at >= since, EmailMessage.simulated.is_(False)).group_by(EmailMessage.workspace_id)).all())
    events = db.execute(select(EmailEvent.workspace_id, EmailEvent.type, func.count()).where(
        EmailEvent.occurred_at >= since, EmailEvent.simulated.is_(False),
        EmailEvent.type.in_(("bounced", "complained"))).group_by(EmailEvent.workspace_id, EmailEvent.type)).all()
    alerts = []
    for ws_id, etype, n in events:
        total = sent.get(ws_id, 0)
        if total < settings.alert_min_sends_for_rate:
            continue
        rate = n / total
        warn, crit = ((settings.alert_bounce_rate_warning, settings.alert_bounce_rate_critical) if etype == "bounced"
                      else (settings.alert_complaint_rate_warning, settings.alert_complaint_rate_critical))
        if rate < warn:
            continue
        ws = db.get(Workspace, ws_id)
        label = "bounce" if etype == "bounced" else "complaint"
        alerts.append(Alert(
            f"{label}_rate:{ws_id}", "critical" if rate >= crit else "warning",
            f"Workspace '{ws.name if ws else ws_id}': {label} rate {rate:.2%} ({n}/{total} sends, 7 days)",
            "Pause the workspace's campaigns and review its lists. If it continues, suspend its sending domain: "
            "python -m app.cli domains suspend <domain> --reason ... (protects every tenant on the shared account).",
            {"workspace_id": str(ws_id), "type": etype, "count": n, "sent": total, "rate": round(rate, 5)}))
    return alerts


def _ai_alerts(db: Session, now: datetime) -> list[Alert]:
    from app.models import AgentRun

    alerts = []
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    spend = db.scalar(select(func.coalesce(func.sum(AgentRun.cost_usd), 0.0)).where(
        AgentRun.started_at >= day, AgentRun.simulated.is_(False))) or 0.0
    if settings.alert_ai_daily_budget_usd and spend >= settings.alert_ai_daily_budget_usd:
        alerts.append(Alert(f"ai_spend:{day.date()}", "warning",
                            f"AI spend today is ${spend:.2f} (budget ${settings.alert_ai_daily_budget_usd:.2f})",
                            "Settings → AI Research → Agent runs shows which workspace and agent is spending. Check "
                            "for retry loops or a workspace running unusually large jobs.", {"spend_usd": round(spend, 4)}))
    rows = db.execute(select(AgentRun.status, func.count()).where(
        AgentRun.started_at >= now - timedelta(hours=1), AgentRun.simulated.is_(False)).group_by(AgentRun.status)).all()
    counts = dict(rows)
    total = sum(counts.values())
    failed = counts.get("failed", 0)
    if total >= 10 and failed / total >= settings.alert_ai_failure_rate:
        alerts.append(Alert("ai_failure_rate", "warning", f"{failed}/{total} AI calls failed in the last hour",
                            "agent_runs.error shows the cause: credentials, rate limits, refusals or validation.",
                            {"failed": failed, "total": total}))
    return alerts


def db_pool_status() -> dict:
    from app.core.db import engine

    pool = engine.pool
    try:
        size, out, overflow = pool.size(), pool.checkedout(), pool.overflow()
    except AttributeError:  # NullPool etc.
        return {}
    capacity = size + max(getattr(pool, "_max_overflow", 0), 0)
    return {"size": size, "checked_out": out, "overflow": overflow, "capacity": capacity}


def _db_alerts(db: Session) -> list[Alert]:
    alerts = []
    started = time.perf_counter()
    db.execute(text("select 1"))
    latency_ms = (time.perf_counter() - started) * 1000
    if latency_ms > settings.alert_db_latency_ms:
        alerts.append(Alert("db_latency", "warning", f"Database round trip took {latency_ms:.0f} ms",
                            "Check the database's CPU/IO and long-running queries.", {"ms": round(latency_ms)}))
    max_conn = db.scalar(text("select setting::int from pg_settings where name = 'max_connections'")) or 0
    used = db.scalar(text("select count(*) from pg_stat_activity")) or 0
    if max_conn and used / max_conn >= 0.8:
        alerts.append(Alert("db_connections", "critical", f"Database connections at {used}/{max_conn}",
                            "Lower pool sizes or worker concurrency, or use a pooler (Neon pooled endpoint).",
                            {"used": used, "max": max_conn}))
    pool = db_pool_status()
    if pool.get("capacity") and pool["checked_out"] >= pool["capacity"]:
        alerts.append(Alert("db_pool_exhausted", "warning", "This process's connection pool is fully checked out",
                            "Requests will queue for a connection. Look for slow queries or leaked sessions.", pool))
    return alerts


def evaluate(db: Session, now: datetime | None = None) -> list[Alert]:
    now = now or datetime.now(UTC)
    alerts: list[Alert] = []
    for rule in (_provider_alerts, _task_alerts, _queue_alerts):
        alerts += rule()
    for rule in (_job_alerts, _deliverability_alerts, _ai_alerts):
        alerts += rule(db, now)
    alerts += _db_alerts(db)
    return alerts


# --- Delivery ------------------------------------------------------------------------------------------------

def _should_send(alert: Alert) -> bool:
    try:
        return bool(_redis().set(f"mon:alert:{alert.key}", "1", nx=True, ex=settings.alert_cooldown_minutes * 60))
    except redis.RedisError:
        return True  # better a duplicate alert than a missed one


def deliver(alert: Alert) -> None:
    log.error("alert", key=alert.key, severity=alert.severity, summary=alert.summary, **{"details": alert.details})
    if settings.sentry_dsn:
        try:
            import sentry_sdk

            with sentry_sdk.new_scope() as scope:
                scope.fingerprint = ["alert", alert.key]
                scope.set_tag("alert_key", alert.key)
                scope.set_context("alert", {"runbook": alert.runbook, **alert.details})
                sentry_sdk.capture_message(alert.summary, level="fatal" if alert.severity == "critical" else "warning")
        except Exception:  # noqa: BLE001
            log.exception("alert_sentry_failed")
    if settings.alert_webhook_url:
        icon = ":red_circle:" if alert.severity == "critical" else ":warning:"
        try:
            httpx.post(settings.alert_webhook_url, timeout=5, json={
                "text": f"{icon} [{settings.app_env}] {alert.summary}\n> {alert.runbook}"})
        except httpx.HTTPError:
            log.exception("alert_webhook_failed")


def run_checks(db: Session) -> dict:
    heartbeat("worker")
    alerts = evaluate(db)
    sent = 0
    for a in alerts:
        if _should_send(a):
            deliver(a)
            sent += 1
    return {"alerts": len(alerts), "delivered": sent}
