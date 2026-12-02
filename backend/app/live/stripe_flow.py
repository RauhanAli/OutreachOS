"""Stripe test-mode subscription lifecycle, driven by a test clock (no real money, no browser).

Steps: subscribe (card 4242) → upgrade → downgrade → card starts failing → clock advanced past renewal → payment
fails → cancel. Then every real event Stripe emitted for the test customer is signed with the webhook secret and
fed through our own verify_webhook + handle_event (with a scratch organization), so our parsing is proven against
the payload shapes of the account's actual API version, and duplicate delivery is replayed. The test clock (and
with it the customer and subscription) and the scratch organization are deleted at the end.

Hosted Checkout completion itself needs a browser; see the `hosted_checkout_completion` manual check.
"""

import json
import time
import uuid

import stripe

from app.core.config import settings
from app.live import Skip


def _wait_clock(client, clock_id: str, timeout: float = 120) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if client.v1.test_helpers.test_clocks.retrieve(clock_id).status == "ready":
            return
        time.sleep(2)
    raise TimeoutError("test clock did not finish advancing")


def _sign(payload: str, secret: str) -> str:
    ts = int(time.time())
    return f"t={ts},v1={stripe.WebhookSignature._compute_signature(f'{ts}.{payload}', secret)}"


def run_lifecycle() -> dict:
    prices = {p: getattr(settings, f"stripe_price_{p}") for p in ("starter", "growth", "agency")}
    if not (prices["starter"] and prices["growth"]):
        raise Skip("Needs STRIPE_PRICE_STARTER and STRIPE_PRICE_GROWTH.")
    client = stripe.StripeClient(settings.stripe_secret_key)
    steps: dict = {}
    t0 = int(time.time())
    clock = client.v1.test_helpers.test_clocks.create(params={"frozen_time": t0, "name": "outreachos-live-check"})
    org_id = None
    try:
        cust = client.v1.customers.create(params={
            "test_clock": clock.id, "email": "billing-live-check@example.com", "name": "OutreachOS live check",
            "payment_method": "pm_card_visa", "invoice_settings": {"default_payment_method": "pm_card_visa"}})
        sub = client.v1.subscriptions.create(params={
            "customer": cust.id, "items": [{"price": prices["starter"]}], "metadata": {"live_check": "1"}})
        steps["subscribe"] = sub.status
        assert sub.status == "active", sub.status

        item = sub["items"]["data"][0]["id"]
        sub = client.v1.subscriptions.update(sub.id, params={"items": [{"id": item, "price": prices["growth"]}],
                                                             "proration_behavior": "create_prorations"})
        steps["upgrade"] = sub["items"]["data"][0]["price"]["id"] == prices["growth"]
        sub = client.v1.subscriptions.update(sub.id, params={"items": [{"id": item, "price": prices["starter"]}],
                                                             "proration_behavior": "none"})
        steps["downgrade"] = sub["items"]["data"][0]["price"]["id"] == prices["starter"]

        # From now on every charge fails; advancing past the period end triggers the renewal invoice.
        pm = client.v1.payment_methods.attach("pm_card_chargeCustomerFail", params={"customer": cust.id})
        client.v1.customers.update(cust.id, params={"invoice_settings": {"default_payment_method": pm.id}})
        client.v1.test_helpers.test_clocks.advance(clock.id, params={"frozen_time": t0 + 32 * 86400})
        _wait_clock(client, clock.id)
        sub = client.v1.subscriptions.retrieve(sub.id)
        steps["after_failed_renewal"] = sub.status
        assert sub.status in ("past_due", "unpaid"), sub.status

        sub = client.v1.subscriptions.cancel(sub.id)
        steps["cancel"] = sub.status
        assert sub.status == "canceled"

        # Replay the real events through our webhook handling.
        events = [e for e in client.v1.events.list(params={"limit": 100, "created": {"gte": t0 - 60}}).auto_paging_iter()
                  if (e.data.object.get("customer") == cust.id)]
        events.sort(key=lambda e: e.created)
        steps["events"] = sorted({e.type for e in events})
        org_id, replay = _replay(events, cust.id)
        steps.update(replay)
        assert replay["final_status"] == "canceled", replay
        assert replay["saw_past_due"], replay
        assert replay["duplicates_ignored"], replay
    finally:
        try:
            client.v1.test_helpers.test_clocks.delete(clock.id)  # deletes the customer and its subscriptions
        except stripe.StripeError:
            pass
        if org_id:
            _drop_org(org_id)
    return {"detail": f"subscribe→upgrade→downgrade→failed renewal→cancel OK; {len(steps['events'])} event types "
                      "replayed through verify_webhook + handle_event", "steps": steps}


def _replay(events, customer_id: str) -> tuple[uuid.UUID, dict]:
    from app.api.routes.webhooks import _first_time
    from app.core.db import SessionLocal
    from app.models import Invoice, Organization, Subscription
    from app.services import billing

    secret = settings.stripe_webhook_secret or "whsec_live_check_local"
    saved_secret, saved_latest = settings.stripe_webhook_secret, billing._latest_subscription
    settings.stripe_webhook_secret = secret
    # Parse each event's own snapshot (in production the handler re-fetches current state; here that would be
    # "canceled" for every event and hide whether the intermediate payloads parse).
    billing._latest_subscription = lambda obj: obj
    statuses, duplicates_ignored = [], True
    try:
        with SessionLocal() as db:
            org = Organization(name="Stripe live check (scratch)", stripe_customer_id=customer_id)
            db.add(org)
            db.commit()
            org_id = org.id
            for attempt in (1, 2):  # second pass = Stripe redelivering every event
                for e in events:
                    payload = json.dumps(e.to_dict())
                    event = billing.verify_webhook(payload.encode(), _sign(payload, secret))
                    first = _first_time(db, "stripe-live-check", event["id"], event["type"])
                    if attempt == 2 and first:
                        duplicates_ignored = False
                    if first:
                        billing.handle_event(db, event.to_dict())
                        db.flush()
                        sub = db.query(Subscription).filter_by(organization_id=org_id).first()
                        if sub:
                            statuses.append(sub.status)
                    db.commit()
            sub = db.query(Subscription).filter_by(organization_id=org_id).one()
            invoices = db.query(Invoice).filter_by(organization_id=org_id).all()
            return org_id, {"final_status": sub.status, "final_plan": sub.plan, "saw_past_due": "past_due" in statuses,
                            "status_sequence": statuses, "duplicates_ignored": duplicates_ignored,
                            "invoices": sorted(i.status for i in invoices)}
    finally:
        settings.stripe_webhook_secret, billing._latest_subscription = saved_secret, saved_latest


def _drop_org(org_id) -> None:
    from sqlalchemy import delete

    from app.core.db import SessionLocal
    from app.models import Organization, WebhookEvent

    with SessionLocal() as db:
        db.execute(delete(WebhookEvent).where(WebhookEvent.provider == "stripe-live-check"))
        org = db.get(Organization, org_id)
        if org:
            db.delete(org)
        db.commit()
