"""Per-workspace sending identities.

Rules enforced here (and nowhere else; routes, the dispatcher and reply sending all call into this module):

1. A domain belongs to at most one workspace (DB unique constraint). Unverified claims held by another workspace
   expire after CLAIM_TTL so a domain cannot be squatted.
2. A From address may only be used if its exact domain is registered to the *sending* workspace, is `verified`, is not
   suspended, and was verified with the transport that will carry the mail. Simulated (dev sink) identities are never
   accepted by a real transport.
3. Verification state comes only from the provider (refresh / background job). Nothing a client sends can set it.
4. Every change is written to the audit log.
"""

import re
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, Conflict, NotFound
from app.core.logging import log
from app.integrations.email.domains import DomainProviderError, DomainState, get_domain_provider
from app.models import SendingDomain
from app.models.enums import Role
from app.services.audit import audit, audit_ctx

CLAIM_TTL = timedelta(hours=72)  # unverified claims older than this can be taken over (SES also stops checking at 72 h)
MAX_DOMAINS_PER_WORKSPACE = 10
# Domains no customer can prove ownership of. Claiming them would only squat them.
FREEMAIL = {"gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "live.com", "msn.com", "yahoo.com",
            "icloud.com", "me.com", "aol.com", "proton.me", "protonmail.com", "gmx.com", "yandex.com", "zoho.com"}
_LABEL = re.compile(r"^(?!-)[a-z0-9-]{1,63}(?<!-)$")


class SenderNotAuthorized(AppError):
    status_code = 403
    code = "sender_not_authorized"


def normalize_domain(value: str) -> str:
    d = (value or "").strip().lower().rstrip(".")
    if "@" in d:
        d = d.rsplit("@", 1)[1]
    d = d.removeprefix("http://").removeprefix("https://").split("/")[0]
    try:
        d = d.encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise AppError("Enter a valid domain name, e.g. mail.example.com", code="invalid_domain") from exc
    labels = d.split(".")
    if len(d) > 253 or len(labels) < 2 or not all(_LABEL.match(x) for x in labels) or labels[-1].isdigit():
        raise AppError("Enter a valid domain name, e.g. mail.example.com", code="invalid_domain")
    if d in FREEMAIL:
        raise AppError("Free email providers can't be used as sending domains. Use a domain you own.",
                       code="invalid_domain")
    return d


def email_domain(address: str | None) -> str | None:
    if not address or address.count("@") != 1:
        return None
    try:
        return normalize_domain(address.split("@", 1)[1])
    except AppError:
        return None


def domain_out(d: SendingDomain) -> dict:
    return {"id": str(d.id), "domain": d.domain, "status": d.status, "provider": d.provider,
            "provider_status": d.provider_status, "simulated": d.simulated, "dns_records": d.dns_records or [],
            "status_reason": d.status_reason, "last_error": d.last_error, "verified_at": d.verified_at,
            "last_checked_at": d.last_checked_at, "suspended_at": d.suspended_at, "created_at": d.created_at,
            "usable": _unusable_reason(d, settings.email_transport) is None}


def list_domains(db: Session, ctx) -> list[SendingDomain]:
    return list(db.scalars(select(SendingDomain).where(SendingDomain.workspace_id == ctx.workspace_id)
                           .order_by(SendingDomain.created_at)).all())


def get_domain(db: Session, ctx, domain_id: uuid.UUID) -> SendingDomain:
    d = db.scalar(select(SendingDomain).where(SendingDomain.id == domain_id, SendingDomain.workspace_id == ctx.workspace_id))
    if not d:
        raise NotFound("Sending domain not found")  # same answer whether it doesn't exist or isn't yours
    return d


def _audit(db: Session, d: SendingDomain, action: str, actor_user_id=None, **meta) -> None:
    """Domain audit entries always carry the organization (the audit-log view is filtered by it)."""
    from app.models import Workspace

    ws = db.get(Workspace, d.workspace_id)
    audit(db, action, organization_id=ws.organization_id if ws else None, workspace_id=d.workspace_id,
          actor_user_id=actor_user_id, entity_type="sending_domain", entity_id=d.id, meta={"domain": d.domain, **meta})


# --- DNS guidance --------------------------------------------------------------------------------

def _dmarc_record(domain: str, lookup: bool = True) -> dict:
    found = None
    try:
        if not lookup:
            raise ImportError  # simulated identity: no DNS lookups
        import dns.exception
        import dns.resolver

        try:
            txts = [b"".join(r.strings).decode(errors="replace")
                    for r in dns.resolver.resolve(f"_dmarc.{_org_domain(domain)}", "TXT", lifetime=4)]
            found = any(t.lower().startswith("v=dmarc1") for t in txts)
        except (dns.exception.DNSException, UnicodeError):
            found = False
    except ImportError:
        pass
    org = _org_domain(domain)
    return {"purpose": "DMARC", "type": "TXT", "name": f"_dmarc.{org}",
            "value": f"v=DMARC1; p=none; rua=mailto:dmarc-reports@{org}", "priority": None,
            "status": None if found is None else ("found" if found else "missing"), "required": False,
            "note": "Recommended (required by Gmail and Yahoo for bulk senders). Start with p=none, move to "
                    "p=quarantine once SPF/DKIM pass. Keep your existing record if you already have one."}


def _org_domain(domain: str) -> str:
    from app.services.discovery import normalize_domain as registrable

    return registrable(domain) or domain


def _apply_state(db: Session, d: SendingDomain, state: DomainState, actor_user_id=None, workspace=None) -> None:
    now = datetime.now(UTC)
    old = d.status
    d.provider_identity_id = state.identity_id
    d.provider_status = state.provider_status
    d.dns_records = [*state.records, _dmarc_record(d.domain, lookup=not d.simulated)]
    d.last_checked_at, d.last_error = now, None
    if d.status == "suspended":
        pass  # only an operator lifts a suspension; provider state is still recorded above
    elif state.verified:
        d.status, d.status_reason = "verified", None
        d.verified_at = d.verified_at or now
    elif old == "verified":
        # Was verified, provider no longer says so (e.g. DNS records removed): stop sending immediately.
        d.status = "failed"
        d.status_reason = f"The provider no longer reports this domain as verified (status: {state.provider_status})."
    elif state.failed:
        d.status, d.status_reason = "failed", "The provider could not find the DNS records. Check them and refresh."
    else:
        d.status, d.status_reason = "pending", None
    if d.status != old:
        _audit(db, d, "sending_domain.status_changed", actor_user_id, **{"from": old, "to": d.status},
               provider_status=state.provider_status)


# --- Lifecycle -----------------------------------------------------------------------------------

def register_domain(db: Session, ctx, raw_domain: str) -> SendingDomain:
    ctx.require(Role.admin)
    domain = normalize_domain(raw_domain)
    transport = settings.email_transport
    existing = db.scalar(select(SendingDomain).where(SendingDomain.domain == domain).with_for_update())
    if existing and existing.workspace_id == ctx.workspace_id:
        raise Conflict("This domain is already registered to this workspace.", code="domain_exists")
    if existing:
        # Only a claim that was NEVER verified expires. A domain that was verified and later failed (e.g. a DNS
        # outage) stays with its workspace: otherwise a temporary DNS problem would let anyone take it over.
        stale = (existing.status in ("pending", "failed") and existing.verified_at is None
                 and existing.created_at < datetime.now(UTC) - CLAIM_TTL)
        if not stale:
            # Deliberately vague: don't reveal which customer uses the domain.
            raise Conflict("This domain can't be registered. If you own it, contact support.", code="domain_unavailable")
        _release_stale_claim(db, existing)
    _check_overlap(db, ctx.workspace_id, domain)
    count = len(list_domains(db, ctx))
    if count >= MAX_DOMAINS_PER_WORKSPACE:
        raise AppError(f"A workspace can have at most {MAX_DOMAINS_PER_WORKSPACE} sending domains.", code="domain_limit")

    d = SendingDomain(workspace_id=ctx.workspace_id, domain=domain, provider=transport, status="pending",
                      created_by=ctx.user.id, dns_records=[])
    db.add(d)
    try:
        db.flush()  # claim the domain BEFORE creating anything at the provider; a concurrent claim fails here
    except IntegrityError as exc:
        raise Conflict("This domain can't be registered. If you own it, contact support.",
                       code="domain_unavailable") from exc
    try:
        provider = get_domain_provider(transport)
        state = provider.create(domain)
    except DomainProviderError as exc:
        log.warning("sending_domain_create_failed", domain=domain, error=exc.message, kind=exc.kind)
        from app.services.monitoring import record_provider_failure

        record_provider_failure(transport, "domain_create", exc.kind)
        if exc.kind == "duplicate":
            raise Conflict(exc.message, code="domain_unavailable") from exc
        if exc.kind == "auth":
            # The platform's credentials are wrong: the customer can't fix this, so don't show them the details.
            raise AppError("Sending domains can't be added right now. Our team has been notified.",
                           code="provider_misconfigured") from exc
        msg = ("The email provider is temporarily unavailable. Please try again in a few minutes." if exc.transient
               else exc.message)
        raise AppError(msg, code="provider_unavailable" if exc.transient else "provider_error") from exc
    d.simulated = provider.simulated
    _apply_state(db, d, state, ctx.user.id, ctx.workspace)
    audit_ctx(db, ctx, "sending_domain.registered", "sending_domain", d.id, domain=domain, provider=transport,
              status=d.status, simulated=d.simulated)
    return d


def _reserved_domains() -> set[str]:
    """The platform's own sending domain (system mail) and its registrable parent. No tenant may claim them, a
    subdomain of them, or a parent of them."""
    out = {d.strip().lower() for d in (settings.reserved_sending_domains or "").split(",") if d.strip()}
    if settings.message_id_domain:
        out |= {settings.message_id_domain.lower(), _org_domain(settings.message_id_domain.lower())}
    return out


def _related(a: str, b: str) -> bool:
    return a == b or a.endswith("." + b) or b.endswith("." + a)


def _check_overlap(db: Session, workspace_id: uuid.UUID, domain: str) -> None:
    """Refuse a domain that is a parent or subdomain of one held by ANOTHER workspace (or the platform). In a shared
    SES account a subdomain inherits its parent's verification, so `x.acme.io` registered by workspace B would be
    sendable on the strength of workspace A's DNS. Within one workspace, overlap is fine."""
    if any(_related(domain, r) for r in _reserved_domains()):
        raise Conflict("This domain can't be registered. If you own it, contact support.", code="domain_unavailable")
    labels = domain.split(".")
    ancestors = [".".join(labels[i:]) for i in range(1, len(labels) - 1)]
    clash = db.scalar(select(SendingDomain.id).where(
        SendingDomain.workspace_id != workspace_id,
        (SendingDomain.domain.in_(ancestors)) | (SendingDomain.domain.like("%." + _like_escape(domain), escape="\\"))))
    if clash:
        raise Conflict("This domain can't be registered. If you own it, contact support.", code="domain_unavailable")


def _like_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _release_stale_claim(db: Session, d: SendingDomain) -> None:
    try:
        if d.provider_identity_id:
            get_domain_provider(d.provider).delete(d.provider_identity_id, d.domain)
    except DomainProviderError as exc:
        raise AppError("This domain can't be registered right now. Please try again later.",
                       code="provider_unavailable") from exc
    _audit(db, d, "sending_domain.claim_expired", status=d.status, claimed_at=d.created_at.isoformat())
    db.delete(d)
    db.flush()


def refresh_domain(db: Session, d: SendingDomain, *, actor_user_id=None, workspace=None, trigger: bool = True) -> SendingDomain:
    """Re-read verification state from the provider. Provider outages never change the stored status."""
    try:
        provider = get_domain_provider(d.provider)
        state = provider.verify(d.provider_identity_id or d.domain, d.domain) if trigger else \
            provider.get(d.provider_identity_id or d.domain, d.domain)
    except DomainProviderError as exc:
        from app.services.monitoring import record_provider_failure

        record_provider_failure(d.provider, "domain_refresh", exc.kind)
        d.last_checked_at = datetime.now(UTC)
        if exc.transient:
            d.last_error = f"{exc.message}. Status unchanged; will retry."
            return d
        old = d.status
        d.last_error = exc.message
        if exc.not_found and d.status != "suspended":
            d.status, d.status_reason = "failed", "The identity no longer exists at the provider. Remove and re-add it."
        if d.status != old:
            _audit(db, d, "sending_domain.status_changed", actor_user_id, **{"from": old, "to": d.status},
                   error=exc.message)
        return d
    _apply_state(db, d, state, actor_user_id, workspace)
    return d


def remove_domain(db: Session, ctx, d: SendingDomain) -> None:
    ctx.require(Role.admin)
    if d.workspace_id != ctx.workspace_id:  # defence in depth; get_domain already scopes
        raise NotFound("Sending domain not found")
    delete_provider_identity(d)
    audit_ctx(db, ctx, "sending_domain.removed", "sending_domain", d.id, domain=d.domain, provider=d.provider)
    db.delete(d)


def delete_provider_identity(d: SendingDomain) -> None:
    """Delete at the provider before deleting our row: if the provider call fails we keep the row (and so the claim),
    so an orphaned, still-verified identity can never be picked up by another workspace."""
    if not d.provider_identity_id:
        return
    try:
        get_domain_provider(d.provider).delete(d.provider_identity_id, d.domain)
    except DomainProviderError as exc:
        raise AppError("The email provider could not remove this domain right now. Nothing was changed; "
                       "please try again.", code="provider_unavailable") from exc


def set_suspended(db: Session, d: SendingDomain, suspended: bool, reason: str, actor_user_id=None) -> SendingDomain:
    """Operator action (abuse, complaint spikes, chargebacks). There is no customer-facing way to call this."""
    old = d.status
    if suspended:
        d.status, d.status_reason, d.suspended_at = "suspended", reason, datetime.now(UTC)
    elif d.status == "suspended":
        d.status, d.status_reason, d.suspended_at = "pending", f"Suspension lifted: {reason}", None
        refresh_domain(db, d, actor_user_id=actor_user_id, trigger=False)
    _audit(db, d, "sending_domain.suspended" if suspended else "sending_domain.unsuspended", actor_user_id,
           **{"from": old, "to": d.status}, reason=reason)
    return d


# --- Authorisation (called immediately before every send) ----------------------------------------

def _unusable_reason(d: SendingDomain, transport: str) -> str | None:
    if d.status == "suspended":
        return f"Sending domain {d.domain} is suspended."
    if d.status != "verified":
        return f"Sending domain {d.domain} is not verified yet ({d.status})."
    if d.provider != transport:
        return f"Sending domain {d.domain} was verified for {d.provider}, but mail is sent via {transport}. Re-add it."
    if d.simulated and transport != "dev_sink":
        return f"Sending domain {d.domain} was only verified in simulation."
    return None


def authorize_sender(db: Session, workspace_id: uuid.UUID, from_email: str | None, transport: str) -> SendingDomain:
    """Raise SenderNotAuthorized unless `from_email` is on a domain registered to THIS workspace, verified with the
    transport about to send, and not suspended. Reads the database row (never client input) every time."""
    domain = email_domain(from_email)
    if not domain:
        raise SenderNotAuthorized("No valid sender email address is set.")
    d = db.scalar(select(SendingDomain).where(SendingDomain.workspace_id == workspace_id, SendingDomain.domain == domain))
    if not d:
        raise SenderNotAuthorized(f"{domain} is not a sending domain of this workspace. Add and verify it under "
                                  "Settings → Sending domains.")
    reason = _unusable_reason(d, transport)
    if reason:
        raise SenderNotAuthorized(reason)
    return d


def ensure_sender_registered(db: Session, workspace_id: uuid.UUID, from_email: str | None) -> None:
    """Write-time check for sender settings: the domain must at least be registered to this workspace (it may still be
    pending). Sending additionally requires it to be verified (authorize_sender)."""
    if not from_email:
        return
    domain = email_domain(from_email)
    if not domain or not db.scalar(select(SendingDomain.id).where(SendingDomain.workspace_id == workspace_id,
                                                                  SendingDomain.domain == domain)):
        raise SenderNotAuthorized(f"{domain or from_email} is not a sending domain of this workspace. Add it under "
                                  "Settings → Sending domains first.", code="sender_domain_not_registered")


# --- Background refresh --------------------------------------------------------------------------

def refresh_due(db: Session, now: datetime | None = None, batch: int = 50) -> dict:
    """Pending domains are checked every run; verified ones every 6 hours (to catch removed DNS records). Pending
    claims past CLAIM_TTL are marked failed. Each domain commits on its own so one failure can't block the rest."""
    from app.models import Workspace

    now = now or datetime.now(UTC)
    rows = db.scalars(select(SendingDomain).where(
        (SendingDomain.status == "pending")
        | ((SendingDomain.status == "verified")
           & ((SendingDomain.last_checked_at.is_(None)) | (SendingDomain.last_checked_at < now - timedelta(hours=6)))))
        .order_by(SendingDomain.last_checked_at.asc().nulls_first()).limit(batch)).all()
    stats = {"checked": 0, "verified": 0, "failed": 0, "errors": 0}
    for d in rows:
        try:
            if d.status == "pending" and d.created_at < now - CLAIM_TTL:
                d.status = "failed"
                d.status_reason = "Not verified within 72 hours. Check the DNS records, then refresh."
                _audit(db, d, "sending_domain.status_changed", **{"from": "pending", "to": "failed"}, reason="timeout")
            else:
                refresh_domain(db, d, workspace=db.get(Workspace, d.workspace_id), trigger=False)
            db.commit()
            stats["checked"] += 1
            stats["verified"] += d.status == "verified"
            stats["failed"] += d.status == "failed"
        except Exception:  # noqa: BLE001
            db.rollback()
            stats["errors"] += 1
            log.exception("sending_domain_refresh_failed", domain_id=str(d.id))
    return stats
