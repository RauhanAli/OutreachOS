"""Stripe subscription billing: Checkout for new subscriptions / plan changes, Customer Portal for payment
methods, cancellation and invoices, and webhook-driven state sync (Stripe is the source of truth)."""

import uuid
from datetime import UTC, datetime

import stripe
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, NotConfigured
from app.core.logging import log
from app.models import Invoice, Organization, Subscription
from app.services.plans import get_plans, plan_for_price


def _client() -> stripe.StripeClient:
    if not settings.stripe_secret_key:
        raise NotConfigured("Billing is not configured: set STRIPE_SECRET_KEY and STRIPE_PRICE_* variables.")
    return stripe.StripeClient(settings.stripe_secret_key, max_network_retries=2)


def _stripe_failure(exc: stripe.StripeError, operation: str) -> AppError:
    """Record the failure for monitoring and return a customer-safe error."""
    from app.services.monitoring import record_provider_failure

    if isinstance(exc, stripe.AuthenticationError | stripe.PermissionError):
        kind = "auth"
    elif isinstance(exc, stripe.APIConnectionError | stripe.RateLimitError) or (exc.http_status or 0) >= 500:
        kind = "transient"
    else:
        kind = "rejected"
    record_provider_failure("stripe", operation, kind)
    log.warning("stripe_error", operation=operation, kind=kind, error=type(exc).__name__, request_id=exc.request_id)
    if kind == "transient":
        return AppError("Billing is temporarily unavailable. Please try again in a few minutes.", code="billing_unavailable")
    return AppError("Billing could not complete this request. Our team has been notified.", code="billing_error")


def _ts(v) -> datetime | None:
    return datetime.fromtimestamp(v, UTC) if v else None


def ensure_customer(db: Session, org: Organization, email: str) -> str:
    if org.stripe_customer_id:
        return org.stripe_customer_id
    try:
        cust = _client().v1.customers.create(
            params={"name": org.name, "email": email, "metadata": {"organization_id": str(org.id)}},
            options={"idempotency_key": f"customer-{org.id}"})  # a double click never creates two customers
    except stripe.StripeError as exc:
        raise _stripe_failure(exc, "customer_create") from exc
    org.stripe_customer_id = cust.id
    db.flush()
    return cust.id


def create_checkout(db: Session, ctx, plan_key: str) -> str:
    plan = get_plans().get(plan_key)
    if not plan:
        raise AppError("Unknown plan", code="unknown_plan")
    if not plan.get("stripe_price_id"):
        raise NotConfigured(f"No Stripe price configured for the {plan['name']} plan (STRIPE_PRICE_{plan_key.upper()}).")
    org = ctx.workspace.organization
    customer = ensure_customer(db, org, ctx.user.email)
    sub = db.scalar(select(Subscription).where(Subscription.organization_id == org.id))
    client = _client()
    try:
        return _checkout_url(client, org, customer, sub, plan, plan_key)
    except stripe.StripeError as exc:
        raise _stripe_failure(exc, "checkout") from exc


def _checkout_url(client, org, customer, sub, plan, plan_key) -> str:
    if sub and sub.stripe_subscription_id and sub.status in ("active", "trialing", "past_due"):
        # Plan change on an existing subscription: hand off to the portal's update flow.
        session = client.v1.billing_portal.sessions.create(params={
            "customer": customer, "return_url": f"{settings.app_base_url}/app/billing",
            "flow_data": {"type": "subscription_update", "subscription_update": {"subscription": sub.stripe_subscription_id}},
        })
        return session.url
    session = client.v1.checkout.sessions.create(params={
        "mode": "subscription", "customer": customer, "line_items": [{"price": plan["stripe_price_id"], "quantity": 1}],
        "success_url": f"{settings.app_base_url}/app/billing?checkout=success",
        "cancel_url": f"{settings.app_base_url}/app/billing?checkout=cancelled",
        "client_reference_id": str(org.id), "allow_promotion_codes": True,
        "subscription_data": {"metadata": {"organization_id": str(org.id), "plan": plan_key}},
    })
    return session.url


def create_portal(db: Session, ctx) -> str:
    org = ctx.workspace.organization
    customer = ensure_customer(db, org, ctx.user.email)
    try:
        return _client().v1.billing_portal.sessions.create(
            params={"customer": customer, "return_url": f"{settings.app_base_url}/app/billing"}).url
    except stripe.StripeError as exc:
        raise _stripe_failure(exc, "portal") from exc


def verify_webhook(payload: bytes, signature: str | None) -> stripe.Event:
    if not settings.stripe_webhook_secret:
        raise NotConfigured("STRIPE_WEBHOOK_SECRET is not set")
    try:
        return stripe.Webhook.construct_event(payload, signature or "", settings.stripe_webhook_secret)
    except (ValueError, stripe.SignatureVerificationError) as exc:
        raise AppError("Invalid Stripe signature", code="invalid_signature") from exc


def _org_for(db: Session, obj: dict) -> Organization | None:
    org_id = (obj.get("metadata") or {}).get("organization_id") or obj.get("client_reference_id")
    if org_id:
        try:
            return db.get(Organization, uuid.UUID(org_id))
        except ValueError:
            pass
    cust = obj.get("customer")
    return db.scalar(select(Organization).where(Organization.stripe_customer_id == cust)) if cust else None


def sync_subscription(db: Session, obj: dict) -> None:
    org = _org_for(db, obj)
    if not org:
        log.warning("stripe_subscription_unknown_org", subscription=obj.get("id"))
        return
    sub = db.scalar(select(Subscription).where(Subscription.organization_id == org.id)) or Subscription(organization_id=org.id)
    db.add(sub)
    items = (obj.get("items") or {}).get("data") or []
    price_id = items[0]["price"]["id"] if items else None
    item = items[0] if items else {}
    sub.stripe_subscription_id = obj["id"]
    sub.stripe_price_id = price_id
    sub.plan = plan_for_price(price_id) or (obj.get("metadata") or {}).get("plan") or sub.plan or "starter"
    sub.status = obj.get("status", sub.status)
    sub.cancel_at_period_end = bool(obj.get("cancel_at_period_end"))
    sub.current_period_start = _ts(obj.get("current_period_start") or item.get("current_period_start"))
    sub.current_period_end = _ts(obj.get("current_period_end") or item.get("current_period_end"))
    sub.trial_ends_at = _ts(obj.get("trial_end")) or sub.trial_ends_at
    if not org.stripe_customer_id and obj.get("customer"):
        org.stripe_customer_id = obj["customer"]


def record_invoice(db: Session, obj: dict) -> None:
    org = _org_for(db, obj)
    if not org:
        return
    inv = db.scalar(select(Invoice).where(Invoice.stripe_invoice_id == obj["id"])) or Invoice(
        organization_id=org.id, stripe_invoice_id=obj["id"], status=obj.get("status") or "draft")
    db.add(inv)
    inv.number, inv.status = obj.get("number"), obj.get("status") or inv.status
    inv.amount_due_cents, inv.amount_paid_cents = obj.get("amount_due") or 0, obj.get("amount_paid") or 0
    inv.currency = obj.get("currency") or "usd"
    inv.hosted_invoice_url, inv.invoice_pdf = obj.get("hosted_invoice_url"), obj.get("invoice_pdf")
    inv.period_start, inv.period_end = _ts(obj.get("period_start")), _ts(obj.get("period_end"))


def invoice_subscription_id(obj: dict) -> str | None:
    """API versions from 2025-03-31 (basil) moved `invoice.subscription` to
    `invoice.parent.subscription_details.subscription`; accept both."""
    sub = obj.get("subscription")
    if not sub:
        sub = (((obj.get("parent") or {}).get("subscription_details")) or {}).get("subscription")
    if isinstance(sub, dict):
        sub = sub.get("id")
    return sub


def _latest_subscription(obj: dict) -> dict:
    """Stripe does not guarantee event order, so an older `subscription.updated` can arrive after a newer one.
    When the API is configured, sync from the subscription's current state instead of the event snapshot."""
    if not settings.stripe_secret_key or not obj.get("id"):
        return obj
    try:
        return _client().v1.subscriptions.retrieve(obj["id"]).to_dict()
    except stripe.StripeError as exc:
        # Raise so the webhook returns 5xx and Stripe redelivers, rather than syncing a possibly stale snapshot.
        raise _stripe_failure(exc, "subscription_retrieve") from exc


def handle_event(db: Session, event: dict) -> None:
    etype, obj = event["type"], event["data"]["object"]
    if etype in ("customer.subscription.created", "customer.subscription.updated", "customer.subscription.deleted"):
        sync_subscription(db, _latest_subscription(obj))
    elif etype == "checkout.session.completed" and obj.get("subscription"):
        org = _org_for(db, obj)
        if org and not org.stripe_customer_id:
            org.stripe_customer_id = obj.get("customer")
        try:
            sync_subscription(db, _client().v1.subscriptions.retrieve(obj["subscription"]).to_dict())
        except NotConfigured:
            pass
    elif etype.startswith("invoice."):
        record_invoice(db, obj)
        sub_id = invoice_subscription_id(obj)
        if etype == "invoice.payment_failed" and sub_id:
            sub = db.scalar(select(Subscription).where(Subscription.stripe_subscription_id == sub_id))
            if sub and sub.status in ("active", "trialing"):
                sub.status = "past_due"  # the subscription.updated event that follows carries Stripe's final status
