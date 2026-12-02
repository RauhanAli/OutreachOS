"""Live sending-domain verification (B3) against Resend or SES, through the application's own services.

    python -m app.live domain register     --provider resend --domain lc.yourdomain.com
    python -m app.live domain status       --provider resend --domain lc.yourdomain.com   # refresh from provider
    python -m app.live domain send         --provider resend --domain lc.yourdomain.com --to delivered@resend.dev
    python -m app.live domain cross-tenant --provider resend --domain lc.yourdomain.com
    python -m app.live domain suspend      --provider ses    --domain lc.yourdomain.com
    python -m app.live domain subdomain    --provider ses    --domain lc.yourdomain.com
    python -m app.live domain duplicate    --provider resend --domain <a domain registered in ANOTHER Resend account>
    python -m app.live domain remove       --provider resend --domain lc.yourdomain.com

Uses two dedicated workspaces ("LiveCheck A" owns the domain, "LiveCheck B" is the attacker) in a dedicated
organization, created on first use. Mail is only ever sent to provider test mailboxes (Resend *@resend.dev,
SES *@simulator.amazonses.com) or to addresses listed in LIVE_TEST_RECIPIENTS (your own inboxes).
"""

import os
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.core.config import settings
from app.core.db import SessionLocal
from app.live import Result

SAFE_DOMAINS = {"resend": ("resend.dev",), "ses": ("simulator.amazonses.com",)}
ORG_NAME = "OutreachOS LiveCheck (do not use)"


def _allowed_recipient(provider: str, to: str) -> bool:
    to = to.strip().lower()
    own = {x.strip().lower() for x in os.getenv("LIVE_TEST_RECIPIENTS", "").split(",") if x.strip()}
    return to in own or any(to.endswith("@" + d) for d in SAFE_DOMAINS.get(provider, ()))


class _Ctx:
    """Minimal stand-in for the request WorkspaceContext the services expect."""

    def __init__(self, ws, user):
        from app.models.enums import Role

        self.workspace, self.workspace_id, self.user = ws, ws.id, user
        self.organization_id, self.role = ws.organization_id, Role.owner

    def require(self, _role):
        return None


def _fixture(db):
    from app.models import Membership, Organization, User, Workspace

    org = db.scalar(select(Organization).where(Organization.name == ORG_NAME))
    if not org:
        org = Organization(name=ORG_NAME)
        db.add(org)
        db.flush()
    user = db.scalar(select(User).where(User.email == "livecheck@outreachos.invalid"))
    if not user:
        user = User(email="livecheck@outreachos.invalid", full_name="Live check", password_hash="!disabled")  # noqa: S106 - not a password: login disabled
        db.add(user)
        db.flush()
        db.add(Membership(organization_id=org.id, user_id=user.id, role="owner"))
    wss = {}
    for label in ("A", "B"):
        name = f"LiveCheck {label}"
        ws = db.scalar(select(Workspace).where(Workspace.organization_id == org.id, Workspace.name == name))
        if not ws:
            ws = Workspace(organization_id=org.id, name=name)
            db.add(ws)
            db.flush()
        wss[label] = ws
    db.commit()
    return user, wss["A"], wss["B"]


def _domain_row(db, ws, domain):
    from app.models import SendingDomain

    return db.scalar(select(SendingDomain).where(SendingDomain.workspace_id == ws.id, SendingDomain.domain == domain))


def _transport(provider):
    from app.integrations.email.transports import get_transport

    settings.email_transport = provider
    return get_transport()


def cmd(action: str, provider: str, domain: str, to: str | None) -> list[Result]:
    from app.services import sending_identity as svc

    settings.email_transport = provider
    out: list[Result] = []
    with SessionLocal() as db:
        user, ws_a, ws_b = _fixture(db)
        ctx_a = _Ctx(ws_a, user)
        domain = svc.normalize_domain(domain)

        if action == "register":
            d = svc.register_domain(db, ctx_a, domain)
            db.commit()
            out.append(Result(provider, "domain_register", "passed", f"{domain}: {d.status}",
                              {"provider_status": d.provider_status, "records": d.dns_records}))
            print("\nPublish these DNS records, then run `domain status` until verified:\n")
            for r in d.dns_records:
                flag = "" if r.get("required", True) else "  (recommended)"
                print(f"  {r['type']:<6} {r['name']:<45} {r.get('value') or ''}{flag}")

        elif action == "status":
            d = _domain_row(db, ws_a, domain) or _missing(domain)
            svc.refresh_domain(db, d, trigger=True)
            db.commit()
            status = "passed" if d.status == "verified" else "failed" if d.status == "failed" else "manual"
            out.append(Result(provider, "domain_verify", status,
                              f"{domain}: {d.status} (provider: {d.provider_status}) {d.last_error or ''}".strip(),
                              {"verified_at": d.verified_at, "records": [
                                  {k: r.get(k) for k in ("purpose", "type", "name", "status")} for r in d.dns_records]}))

        elif action == "send":
            out.append(_send(db, ws_a, user, provider, domain, to))

        elif action == "cross-tenant":
            out += _cross_tenant(db, ws_a, ws_b, provider, domain)

        elif action == "suspend":
            d = _domain_row(db, ws_a, domain) or _missing(domain)
            svc.set_suspended(db, d, True, "live check")
            db.commit()
            blocked = _blocked(db, ws_a.id, f"live-check@{domain}", provider)
            svc.set_suspended(db, d, False, "live check done")
            db.commit()
            unblocked = not _blocked(db, ws_a.id, f"live-check@{domain}", provider)
            ok = blocked and unblocked
            out.append(Result(provider, "domain_suspend", "passed" if ok else "failed",
                              f"suspended → sender refused: {blocked}; unsuspended → allowed again: {unblocked} "
                              f"(status now {d.status})"))

        elif action == "subdomain":
            out.append(_subdomain(db, ws_a, ws_b, user, provider, domain))

        elif action == "duplicate":
            from app.core.errors import AppError

            try:
                svc.register_domain(db, ctx_a, domain)
                db.rollback()
                out.append(Result(provider, "duplicate_domain", "failed", "registration was accepted"))
            except AppError as exc:
                db.rollback()
                ok = exc.code == "domain_unavailable"
                out.append(Result(provider, "duplicate_domain", "passed" if ok else "failed",
                                  f"{exc.code}: {exc.message}"))

        elif action == "remove":
            d = _domain_row(db, ws_a, domain) or _missing(domain)
            ident = d.provider_identity_id
            svc.remove_domain(db, ctx_a, d)
            db.commit()
            from app.integrations.email.domains import DomainProviderError, get_domain_provider

            try:
                get_domain_provider(provider).get(ident, domain)
                gone = False
            except DomainProviderError as exc:
                gone = exc.not_found
            out.append(Result(provider, "domain_remove", "passed" if gone else "failed",
                              f"identity {'deleted' if gone else 'STILL PRESENT'} at the provider"))
        else:
            raise SystemExit(f"unknown action {action}")
    return out


def _missing(domain):
    raise SystemExit(f"{domain} is not registered to LiveCheck A; run `domain register` first.")


def _blocked(db, ws_id, sender, provider) -> bool:
    from app.services.sending_identity import SenderNotAuthorized, authorize_sender

    try:
        authorize_sender(db, ws_id, sender, provider)
        return False
    except SenderNotAuthorized:
        return True


def _contact(db, ws, email):
    from app.models import Contact

    c = db.scalar(select(Contact).where(Contact.workspace_id == ws.id, Contact.email == email))
    if not c:
        c = Contact(workspace_id=ws.id, full_name="Live check", email=email, email_status="verified", status="qualified")
        db.add(c)
        db.flush()
    return c


def _send(db, ws_a, user, provider, domain, to) -> Result:
    """One real email from LiveCheck A, through authorize_sender + build_outbound + the real transport. Stored as
    an EmailMessage so delivery/bounce/complaint webhooks can be matched to it (check with `domain events`)."""
    from app.models import EmailMessage
    from app.services.campaigns import build_outbound
    from app.services.sending_identity import authorize_sender

    if not to or not _allowed_recipient(provider, to):
        raise SystemExit(f"--to must be a provider test address ({', '.join(SAFE_DOMAINS[provider])}) or listed in "
                         "LIVE_TEST_RECIPIENTS. Never send to anyone who hasn't agreed to receive it.")
    sender = f"live-check@{domain}"
    ws_a.settings = {**(ws_a.settings or {}), "sender_email": sender, "sender_name": "OutreachOS live check",
                     "postal_address": "Live check, not a real address", "company_legal_name": "OutreachOS live check"}
    authorize_sender(db, ws_a.id, sender, provider)
    c = _contact(db, ws_a, to.lower())
    msg = EmailMessage(workspace_id=ws_a.id, contact_id=c.id, to_email=to.lower(), from_email=sender,
                       subject=f"OutreachOS live check {datetime.now(UTC):%Y-%m-%d %H:%M}",
                       body_text="Integration test message. No action needed.", status="sending",
                       message_id_header=f"<{uuid.uuid4().hex}@{settings.message_id_domain}>", transport=provider)
    db.add(msg)
    db.flush()
    result = _transport(provider).send(build_outbound(ws_a, None, msg, None))
    msg.status, msg.sent_at, msg.provider_message_id = "sent", datetime.now(UTC), result.provider_message_id
    db.commit()
    return Result(provider, "send", "passed", f"accepted by {provider} for {to}; confirm delivery in the inbox / "
                  "provider dashboard, and webhook events with `domain events`",
                  {"provider_message_id": result.provider_message_id, "message_row": str(msg.id)})


def events(provider: str) -> list[Result]:
    """Delivery/bounce/complaint webhook events received for messages sent by `domain send`."""
    from app.models import EmailEvent, EmailMessage

    with SessionLocal() as db:
        _, ws_a, _ = _fixture(db)
        rows = db.execute(select(EmailMessage.to_email, EmailMessage.status, EmailEvent.type, EmailEvent.occurred_at)
                          .outerjoin(EmailEvent, EmailEvent.message_id == EmailMessage.id)
                          .where(EmailMessage.workspace_id == ws_a.id, EmailMessage.transport == provider)
                          .order_by(EmailMessage.created_at)).all()
    got = [{"to": r[0], "message_status": r[1], "event": r[2], "at": r[3]} for r in rows]
    types = {g["event"] for g in got if g["event"]}
    return [Result(provider, "webhook_events", "passed" if types else "manual",
                   f"events received: {sorted(types) or 'none yet (is the webhook endpoint public and registered?)'}",
                   {"messages": got})]


def _cross_tenant(db, ws_a, ws_b, provider, domain) -> list[Result]:
    """Workspace B tries to send as A's verified domain, with the sender forced straight into B's data (bypassing
    the API's write-time check). The real transport is wrapped: any call to it is a failure."""
    from app.models import Campaign, EmailMessage, Enrollment, SequenceStep
    from app.services import campaigns as campaign_svc

    sender = f"ceo@{domain}"
    a_row = _domain_row(db, ws_a, domain) or _missing(domain)
    if a_row.status != "verified":
        raise SystemExit(f"{domain} must be verified for workspace A first (it is {a_row.status}).")
    transport_name = _transport(provider).name
    calls = []

    class Guard:
        name, real = transport_name, True

        def send(self, email):  # pragma: no cover - reaching this is the failure being tested for
            from app.integrations.email.transports import TransportError

            calls.append(email.from_email)  # nothing is sent: the real transport is never called
            raise TransportError("cross-tenant send reached the transport (blocked by the live-check guard)")

    sent_before = _ses_sent_24h() if provider == "ses" else None
    ws_b.settings = {**(ws_b.settings or {}), "sender_email": sender, "sender_name": "Attacker",
                     "postal_address": "x", "daily_send_limit": 10}
    camp = Campaign(workspace_id=ws_b.id, name=f"cross-tenant {uuid.uuid4().hex[:6]}", status="active",
                    sender_email=sender, sender_name="Attacker", daily_limit=10, send_window_start=0,
                    send_window_end=24, send_days=list(range(7)))
    db.add(camp)
    db.flush()
    db.add(SequenceStep(workspace_id=ws_b.id, campaign_id=camp.id, step_number=1, delay_days=0))
    to = "delivered@resend.dev" if provider == "resend" else "success@simulator.amazonses.com"
    c = _contact(db, ws_b, to)
    enr = Enrollment(workspace_id=ws_b.id, campaign_id=camp.id, contact_id=c.id, status="active",
                     next_send_at=datetime.now(UTC) - timedelta(minutes=1))
    db.add(enr)
    db.flush()
    db.add(EmailMessage(workspace_id=ws_b.id, campaign_id=camp.id, enrollment_id=enr.id, contact_id=c.id,
                        step_number=1, to_email=to, subject="x", body_text="x", status="approved"))
    db.commit()
    # Only this enrollment is processed (never dispatch_due, which would touch every due enrollment in the DB).
    outcome = campaign_svc._process_enrollment(db, enr, camp, Guard(), datetime.now(UTC))
    db.commit()
    blocked_reason = enr.error
    camp.status = "paused"
    db.commit()
    # Must be blocked by the sender rule specifically, not by an unrelated guard (window, quota) that ran first.
    by_sender_rule = "not a sending domain of this workspace" in (blocked_reason or "")
    results = [Result(provider, "cross_tenant_dispatch",
                      "passed" if outcome == "deferred" and not calls and by_sender_rule else "failed",
                      f"outcome={outcome}, transport calls={len(calls)}, reason: {blocked_reason}")]
    results.append(Result(provider, "cross_tenant_authorize", "passed" if _blocked(db, ws_b.id, sender, provider)
                          and not _blocked(db, ws_a.id, sender, provider) else "failed",
                          "B refused, A (owner) allowed"))
    if sent_before is not None:
        results.append(Result(provider, "cross_tenant_provider_counter", "manual",
                              f"SES SentLast24Hours before={sent_before}, after={_ses_sent_24h()} (eventually "
                              "consistent; re-check in a few minutes: it must not increase from this test)"))
    return results


def _ses_sent_24h():
    import boto3

    return (boto3.client("sesv2", region_name=settings.aws_region).get_account().get("SendQuota") or {}).get(
        "SentLast24Hours")


def _subdomain(db, ws_a, ws_b, user, provider, domain) -> Result:
    """(1) Workspace B cannot register a subdomain of A's domain (our rule). (2) For SES: does the provider report a
    never-DNS-verified subdomain as verified by inheritance? Created directly at the provider (bypassing our rule)
    under a random label, inspected, then deleted."""
    from app.core.errors import AppError
    from app.integrations.email.domains import get_domain_provider
    from app.services import sending_identity as svc

    sub = f"lc{uuid.uuid4().hex[:6]}.{domain}"
    try:
        svc.register_domain(db, _Ctx(ws_b, user), sub)
        db.rollback()
        return Result(provider, "subdomain_rule", "failed", f"workspace B registered {sub}")
    except AppError as exc:
        db.rollback()
        rule = exc.code == "domain_unavailable"
    evidence = {"app_rule_refused": rule}
    if provider == "ses":
        p = get_domain_provider("ses")
        state = p.create(sub)
        raw = p.client.get_email_identity(EmailIdentity=sub)
        p.delete(sub, sub)
        evidence |= {"ses_verified_for_sending": raw.get("VerifiedForSendingStatus"),
                     "ses_verification_status": raw.get("VerificationStatus"),
                     "ses_dkim_status": (raw.get("DkimAttributes") or {}).get("Status"),
                     "our_adapter_says_verified": state.verified}
        ok = rule and not state.verified
        detail = (f"app rule refused B: {rule}; SES VerifiedForSendingStatus={raw.get('VerifiedForSendingStatus')} "
                  f"(inheritance {'CONFIRMED' if raw.get('VerifiedForSendingStatus') else 'not observed'}), "
                  f"our adapter treats it as verified: {state.verified}")
    else:
        ok, detail = rule, f"app rule refused B: {rule}"
    return Result(provider, "subdomain_ownership", "passed" if ok else "failed", detail, evidence)
