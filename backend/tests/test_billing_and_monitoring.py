"""Stripe billing flows (signed webhooks, current API-version payload shapes) and production monitoring/alerting.

Stripe is mocked here. These tests prove our handling of Stripe's documented event shapes; they are not a substitute
for the test-mode run described in docs/INTEGRATIONS.md (python -m app.live stripe)."""

import json
import time
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import respx
import stripe

from app.core.config import settings
from app.core.errors import LimitExceeded
from app.models import EmailEvent, EmailMessage, Invoice, Subscription, WebhookEvent, Workspace
from app.services import billing, monitoring, usage
from tests.test_webhooks_and_agents import _sent_message

SECRET = "whsec_test_billing"  # noqa: S105 - test fixture


@pytest.fixture
def stripe_env(monkeypatch):
    monkeypatch.setattr(settings, "stripe_webhook_secret", SECRET)
    monkeypatch.setattr(settings, "stripe_secret_key", None)  # webhook snapshots are used as-is unless overridden
    monkeypatch.setattr(settings, "stripe_price_starter", "price_starter")
    monkeypatch.setattr(settings, "stripe_price_growth", "price_growth")
    monkeypatch.setattr(settings, "stripe_price_agency", "price_agency")


def _org(db, user):
    return db.get(Workspace, uuid.UUID(user["workspaces"][0]["id"])).organization_id


def _post(client, event: dict, *, secret: str = SECRET):
    payload = json.dumps(event)
    ts = int(time.time())
    sig = stripe.WebhookSignature._compute_signature(f"{ts}.{payload}", secret)
    return client.post("/api/v1/webhooks/stripe", content=payload, headers={"stripe-signature": f"t={ts},v1={sig}"})


def _sub_event(org_id, *, price="price_growth", status="active", etype="customer.subscription.updated",
               cancel_at_period_end=False, evt=None):
    now = int(time.time())
    return {"id": evt or f"evt_{uuid.uuid4().hex[:10]}", "type": etype, "data": {"object": {
        "id": "sub_1", "object": "subscription", "customer": "cus_1", "status": status,
        "cancel_at_period_end": cancel_at_period_end, "metadata": {"organization_id": str(org_id)},
        # 2025+ API versions: period fields live on the subscription item.
        "items": {"data": [{"price": {"id": price}, "current_period_start": now, "current_period_end": now + 30 * 86400}]}}}}


def _invoice_event(etype, *, status, paid=0, evt=None, inv="in_1"):
    return {"id": evt or f"evt_{uuid.uuid4().hex[:10]}", "type": etype, "data": {"object": {
        "id": inv, "object": "invoice", "customer": "cus_1", "number": "OOS-0001", "status": status,
        "amount_due": 19900, "amount_paid": paid, "currency": "usd", "hosted_invoice_url": "https://invoice.stripe.com/i/x",
        "invoice_pdf": "https://pay.stripe.com/invoice/x/pdf", "period_start": int(time.time()), "period_end": int(time.time()),
        # Current API version: no top-level `subscription`; it lives under parent.subscription_details.
        "parent": {"type": "subscription_details", "subscription_details": {"subscription": "sub_1"}}}}}


def test_signature_required_and_wrong_secret_rejected(client, user_a, db, stripe_env):
    event = _sub_event(_org(db, user_a))
    assert _post(client, event, secret="whsec_other").status_code == 400  # noqa: S106 - deliberately wrong secret
    r = client.post("/api/v1/webhooks/stripe", content=json.dumps(event), headers={})
    assert r.status_code == 400
    assert db.query(Subscription).one().stripe_subscription_id is None  # only the signup trial exists


def test_duplicate_webhook_is_processed_once(client, user_a, db, stripe_env):
    org = _org(db, user_a)
    assert _post(client, _sub_event(org, evt="evt_same")).status_code == 200
    assert _post(client, _invoice_event("invoice.paid", status="paid", paid=19900, evt="evt_inv")).status_code == 200
    # Redelivery of the same events, after a later change: the stale redelivery must not roll the plan back.
    assert _post(client, _sub_event(org, price="price_agency")).status_code == 200
    assert _post(client, _sub_event(org, evt="evt_same")).status_code == 200
    assert _post(client, _invoice_event("invoice.paid", status="paid", paid=19900, evt="evt_inv")).status_code == 200
    db.expire_all()
    assert db.query(Subscription).one().plan == "agency"
    assert db.query(Invoice).count() == 1
    assert db.query(WebhookEvent).filter_by(provider="stripe").count() == 3


def test_upgrade_downgrade_and_cancellation_change_limits(client, user_a, db, stripe_env):
    org = _org(db, user_a)
    _post(client, _sub_event(org, price="price_starter"))
    assert client.get("/api/v1/billing").json()["limits"]["emails_sent"] == 1000
    _post(client, _sub_event(org, price="price_agency"))  # upgrade
    b = client.get("/api/v1/billing").json()
    assert b["plan"] == "agency" and b["limits"]["emails_sent"] == 50000
    _post(client, _sub_event(org, price="price_growth", cancel_at_period_end=True))  # downgrade + cancel scheduled
    b = client.get("/api/v1/billing").json()
    assert b["plan"] == "growth" and b["limits"]["emails_sent"] == 10000 and b["subscription"]["cancel_at_period_end"]
    usage.check_quota(db, org, "emails_sent")  # still usable until the period ends
    _post(client, _sub_event(org, price="price_growth", status="canceled", etype="customer.subscription.deleted"))
    db.expire_all()
    with pytest.raises(LimitExceeded) as exc:
        usage.check_quota(db, org, "emails_sent")
    assert exc.value.code == "subscription_inactive"


def test_failed_payment_marks_past_due_and_records_invoice_history(client, user_a, db, stripe_env):
    org = _org(db, user_a)
    _post(client, _sub_event(org))
    assert _post(client, _invoice_event("invoice.payment_failed", status="open", inv="in_fail")).status_code == 200
    db.expire_all()
    assert db.query(Subscription).one().status == "past_due"
    usage.check_quota(db, org, "emails_sent")  # past_due keeps access while Stripe retries the card (dunning)
    _post(client, _invoice_event("invoice.paid", status="paid", paid=19900, inv="in_fail"))
    _post(client, _sub_event(org))  # Stripe's follow-up subscription.updated → active
    invoices = client.get("/api/v1/billing").json()["invoices"]
    assert [(i["status"], i["amount_paid_cents"]) for i in invoices] == [("paid", 19900)]
    db.expire_all()
    assert db.query(Subscription).one().status == "active"
    # Dunning exhausted → Stripe marks the subscription unpaid → access stops.
    _post(client, _sub_event(org, status="unpaid"))
    db.expire_all()
    with pytest.raises(LimitExceeded):
        usage.check_quota(db, org, "emails_sent")


def test_out_of_order_events_sync_from_stripe_current_state(client, user_a, db, stripe_env, monkeypatch):
    org = _org(db, user_a)
    current = _sub_event(org, price="price_agency")["data"]["object"]

    class FakeSubs:
        def retrieve(self, sub_id):
            assert sub_id == "sub_1"
            return stripe.StripeObject.construct_from(current, "sk_test")

    class FakeClient:
        class v1:  # noqa: N801
            subscriptions = FakeSubs()

    monkeypatch.setattr(settings, "stripe_secret_key", "sk_test_x")
    monkeypatch.setattr(billing, "_client", lambda: FakeClient())
    _post(client, _sub_event(org, price="price_starter"))  # an old event arriving late
    db.expire_all()
    assert db.query(Subscription).one().plan == "agency"


def test_usage_limit_enforced(db, user_a, stripe_env):
    org = _org(db, user_a)
    usage.record_usage(db, org, "emails_sent", 1000)
    db.commit()
    with pytest.raises(LimitExceeded) as exc:
        usage.check_quota(db, org, "emails_sent")
    assert exc.value.details["remaining"] == 0


def test_checkout_auth_failure_is_safe_and_counted(client, user_a, db, stripe_env, monkeypatch):
    class Boom:
        class v1:  # noqa: N801
            class customers:  # noqa: N801
                @staticmethod
                def create(**_):
                    raise stripe.AuthenticationError("Invalid API Key provided: sk_test_****")

    monkeypatch.setattr(settings, "stripe_secret_key", "sk_test_x")
    monkeypatch.setattr(billing, "_client", lambda: Boom())
    recorded = []
    monkeypatch.setattr(monitoring, "record_provider_failure", lambda *a: recorded.append(a))
    r = client.post("/api/v1/billing/checkout", json={"plan": "growth"})
    assert r.status_code == 400 and r.json()["detail"]["code"] == "billing_error"
    assert "sk_test" not in r.text
    assert recorded == [("stripe", "customer_create", "auth")]


# ---------------- Monitoring and alerting ----------------

@pytest.fixture
def alerts_env(monkeypatch):
    from app.core.ratelimit import get_redis

    get_redis().flushdb()
    monkeypatch.setattr(settings, "alert_webhook_url", "https://hooks.example.test/alert")
    monkeypatch.setattr(settings, "sentry_dsn", None)
    with respx.mock(assert_all_called=False) as mock:
        hook = mock.post("https://hooks.example.test/alert").mock(return_value=httpx.Response(200))
        yield hook


def _keys(alerts):
    return {a.key for a in alerts}


def test_provider_auth_failures_alert_once_per_cooldown(db, alerts_env):
    for _ in range(2):
        monitoring.record_provider_failure("resend", "send", "auth")
    assert not any(k.startswith("provider:") for k in _keys(monitoring.evaluate(db)))  # below threshold
    monitoring.record_provider_failure("resend", "send", "auth")
    alert = next(a for a in monitoring.evaluate(db) if a.key == "provider:resend:send:auth")
    assert alert.severity == "critical" and alert.details["count"] == 3 and "API key" in alert.runbook
    assert monitoring.run_checks(db)["delivered"] >= 1
    assert alerts_env.call_count == 1
    assert "resend send" in json.loads(alerts_env.calls[0].request.content)["text"]
    monitoring.run_checks(db)  # same condition again: suppressed by the cooldown
    assert alerts_env.call_count == 1


def test_transient_failures_alert_only_on_volume_and_tenant_failures_never(db, alerts_env, monkeypatch):
    monkeypatch.setattr(settings, "alert_provider_transient_threshold", 5)
    for _ in range(4):
        monitoring.record_provider_failure("anthropic", "messages", "transient")
    for _ in range(10):
        monitoring.record_provider_failure("apollo", "people_search", "tenant")  # a customer's own bad key
    assert not any(k.startswith("provider:") for k in _keys(monitoring.evaluate(db)))
    monitoring.record_provider_failure("anthropic", "messages", "transient")
    assert "provider:anthropic:transient" in _keys(monitoring.evaluate(db))


def test_bounce_and_complaint_rate_alerts_ignore_small_and_simulated_samples(db, user_a, alerts_env, monkeypatch):
    monkeypatch.setattr(settings, "alert_min_sends_for_rate", 20)
    ws = db.get(Workspace, uuid.UUID(user_a["workspaces"][0]["id"]))
    msgs = [_sent_message(db, ws, f"p{i}@shipco.com")[1] for i in range(20)]
    for m in msgs[:2]:  # 10% bounces
        db.add(EmailEvent(workspace_id=ws.id, message_id=m.id, type="bounced", provider="resend",
                          occurred_at=datetime.now(UTC)))
    db.add(EmailEvent(workspace_id=ws.id, message_id=msgs[3].id, type="complained", provider="resend",
                      occurred_at=datetime.now(UTC), simulated=True))  # simulated: ignored
    db.commit()
    alerts = {a.key: a for a in monitoring.evaluate(db)}
    bounce = alerts[f"bounce_rate:{ws.id}"]
    assert bounce.severity == "critical" and bounce.details["rate"] == 0.1 and "suspend" in bounce.runbook
    assert f"complaint_rate:{ws.id}" not in alerts
    monkeypatch.setattr(settings, "alert_min_sends_for_rate", 100)
    assert f"bounce_rate:{ws.id}" not in _keys(monitoring.evaluate(db))


def test_stuck_messages_task_failures_and_ai_spend_alert(db, user_a, alerts_env, monkeypatch):
    from app.models import AgentRun
    from app.workers.celery_app import _on_task_failure

    ws = db.get(Workspace, uuid.UUID(user_a["workspaces"][0]["id"]))
    _, m = _sent_message(db, ws)
    m.status = "sending"
    db.commit()
    db.query(EmailMessage).filter_by(id=m.id).update({"updated_at": datetime.now(UTC) - timedelta(hours=2)})
    for _ in range(5):
        _on_task_failure(sender=type("T", (), {"name": "app.workers.tasks.dispatch_due_emails"})(), task_id="t",
                         exception=RuntimeError("x"))
    monkeypatch.setattr(settings, "alert_ai_daily_budget_usd", 1.0)
    db.add(AgentRun(workspace_id=ws.id, agent="research", prompt_version="v1", model="claude-opus-5-5",
                    status="succeeded", cost_usd=1.5, simulated=False))
    db.add(AgentRun(workspace_id=ws.id, agent="research", prompt_version="v1", model="simulator",
                    status="succeeded", cost_usd=50, simulated=True))  # simulated runs cost nothing real
    db.commit()
    keys = _keys(monitoring.evaluate(db))
    assert {"messages_stuck_sending", "task:app.workers.tasks.dispatch_due_emails"} <= keys
    spend = next(a for a in monitoring.evaluate(db) if a.key.startswith("ai_spend:"))
    assert spend.details["spend_usd"] == 1.5


def test_worker_health_endpoint_tracks_heartbeat(client, alerts_env):
    r = client.get("/healthz/worker")
    assert r.status_code == 503 and r.json()["status"] == "stale"
    monitoring.heartbeat("worker")
    assert client.get("/healthz/worker").status_code == 200
    ready = client.get("/readyz").json()
    assert ready["database"] == "ok" and "checked_out" in ready["db_pool"]


def test_monitoring_never_raises_when_redis_is_down(db, monkeypatch):
    import redis

    class Dead:
        def __getattr__(self, _):
            raise redis.ConnectionError("down")

    monkeypatch.setattr(monitoring, "_redis", lambda: Dead())
    monitoring.record_provider_failure("resend", "send", "auth")
    monitoring.heartbeat("worker")
    assert monitoring.heartbeat_age("worker") is None
    assert isinstance(monitoring.evaluate(db), list)
