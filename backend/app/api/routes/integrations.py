"""Integration configuration: catalogue, encrypted credentials, connection tests, domain-authentication checks."""

import json
from datetime import UTC, datetime

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import WorkspaceContext, admin_ctx, get_ws
from app.core.config import settings
from app.core.db import get_db
from app.core.errors import AppError, NotFound
from app.core.security import decrypt_secret, encrypt_secret
from app.models import Integration
from app.services.audit import audit_ctx

router = APIRouter(prefix="/integrations", tags=["integrations"])

CATALOG = {
    "apollo": {"kind": "lead_data", "label": "Apollo.io", "description": "Licensed B2B company & contact data for lead discovery.",
               "secrets": ["api_key"], "config": [], "env": "APOLLO_API_KEY",
               "help": "Apollo → Settings → Integrations → API → create a master API key with People Search + Enrichment."},
    "brave": {"kind": "search", "label": "Brave Search", "description": "Web search results used as research sources.",
              "secrets": ["api_key"], "config": [], "env": "BRAVE_SEARCH_API_KEY",
              "help": "api.search.brave.com → create a Data for AI / Web Search subscription token."},
    "tavily": {"kind": "search", "label": "Tavily", "description": "Alternative search API for research.",
               "secrets": ["api_key"], "config": [], "env": "TAVILY_API_KEY", "help": "app.tavily.com → API keys."},
    "imap": {"kind": "inbox", "label": "Mailbox (IMAP)", "description": "Polls your sending mailbox for replies every 2 minutes.",
             "secrets": ["password"], "config": ["host", "port", "username"], "env": None,
             "help": "Google Workspace: host imap.gmail.com, port 993, an App Password. Microsoft 365: outlook.office365.com."},
}


def _platform_status(provider: str) -> bool:
    env = CATALOG[provider]["env"]
    return bool(env and getattr(settings, env.lower(), None))


@router.get("")
def list_integrations(ctx: WorkspaceContext = Depends(get_ws), db: Session = Depends(get_db)):
    rows = {i.provider: i for i in db.scalars(select(Integration).where(Integration.workspace_id == ctx.workspace_id)).all()}
    items = []
    for key, meta in CATALOG.items():
        integ = rows.get(key)
        items.append({"provider": key, **{k: v for k, v in meta.items() if k != "env"},
                      "connected": bool(integ and integ.secret_encrypted and integ.enabled),
                      "platform_configured": _platform_status(key),
                      "status": integ.status if integ else None, "last_error": integ.last_error if integ else None,
                      "last_checked_at": integ.last_checked_at if integ else None,
                      "config_values": (integ.config if integ else {}) or {}})
    platform = [
        {"provider": "anthropic", "label": "Anthropic Claude", "kind": "ai", "configured": bool(settings.anthropic_api_key),
         "env": "ANTHROPIC_API_KEY", "mode": "live" if settings.anthropic_api_key else (
             "simulated (development)" if settings.simulated_ai_allowed else "not configured")},
        {"provider": settings.email_transport, "label": {"dev_sink": "Development email sink", "resend": "Resend",
                                                         "ses": "Amazon SES"}[settings.email_transport],
         "kind": "email_sending", "configured": settings.email_transport != "dev_sink",
         "env": "EMAIL_TRANSPORT", "mode": "simulated — no email leaves the server" if settings.email_transport == "dev_sink" else "live"},
        {"provider": "stripe", "label": "Stripe", "kind": "billing", "configured": bool(settings.stripe_secret_key),
         "env": "STRIPE_SECRET_KEY"},
    ]
    return {"integrations": items, "platform": platform}


class ConnectIn(BaseModel):
    secrets: dict[str, str] = Field(default_factory=dict)
    config: dict[str, str | int] = Field(default_factory=dict)


@router.put("/{provider}")
def connect(provider: str, body: ConnectIn, ctx: WorkspaceContext = Depends(admin_ctx), db: Session = Depends(get_db)):
    meta = CATALOG.get(provider)
    if not meta:
        raise NotFound("Unknown integration")
    integ = db.scalar(select(Integration).where(Integration.workspace_id == ctx.workspace_id, Integration.provider == provider))
    existing = json.loads(decrypt_secret(integ.secret_encrypted) or "{}") if integ and integ.secret_encrypted else {}
    secrets = {k: v.strip() for k, v in body.secrets.items() if k in meta["secrets"] and v and v.strip()}
    merged = {**existing, **secrets}
    missing = [k for k in meta["secrets"] if not merged.get(k)] + [k for k in meta["config"] if not body.config.get(k)]
    if missing:
        raise AppError(f"Missing: {', '.join(missing)}", code="missing_fields")
    if not integ:
        integ = Integration(workspace_id=ctx.workspace_id, provider=provider, kind=meta["kind"])
        db.add(integ)
    integ.secret_encrypted = encrypt_secret(json.dumps(merged))
    new_config = {k: body.config[k] for k in meta["config"]}
    if integ.config and integ.config != new_config:
        integ.cursor = {}  # a different mailbox: its UIDs mean nothing for the old cursor
    integ.config = new_config
    integ.enabled, integ.status, integ.last_error = True, "unverified", None
    audit_ctx(db, ctx, "integration.connected", "integration", provider)  # never log the secret
    db.flush()
    _test(integ, merged)
    db.commit()
    return {"provider": provider, "status": integ.status, "last_error": integ.last_error}


def _test(integ: Integration, secrets: dict) -> None:
    try:
        if integ.provider == "apollo":
            from app.integrations.leads.apollo import ApolloProvider
            ApolloProvider(secrets["api_key"]).verify()
        elif integ.provider == "brave":
            from app.integrations.search.providers import brave_search
            brave_search(secrets["api_key"], "test", 1)
        elif integ.provider == "tavily":
            from app.integrations.search.providers import tavily_search
            tavily_search(secrets["api_key"], "test", 1)
        elif integ.provider == "imap":
            from app.integrations.inbox.imap import current_max_uid
            max_uid = current_max_uid(integ.config["host"], int(integ.config.get("port", 993)), integ.config["username"],
                                      secrets["password"])
            if "last_uid" not in (integ.cursor or {}):
                # Start from "now": only mail arriving after the mailbox is connected is imported.
                integ.cursor = {**(integ.cursor or {}), "last_uid": max_uid}
        integ.status, integ.last_error = "ok", None
    except Exception as exc:  # noqa: BLE001 - surface any provider error to the user
        integ.status, integ.last_error = "error", str(exc)[:500]
    integ.last_checked_at = datetime.now(UTC)


@router.post("/{provider}/test")
def test(provider: str, ctx: WorkspaceContext = Depends(admin_ctx), db: Session = Depends(get_db)):
    integ = db.scalar(select(Integration).where(Integration.workspace_id == ctx.workspace_id, Integration.provider == provider))
    if not integ or not integ.secret_encrypted:
        raise NotFound("Integration not connected")
    _test(integ, json.loads(decrypt_secret(integ.secret_encrypted) or "{}"))
    db.commit()
    return {"provider": provider, "status": integ.status, "last_error": integ.last_error}


@router.delete("/{provider}", status_code=204)
def disconnect(provider: str, ctx: WorkspaceContext = Depends(admin_ctx), db: Session = Depends(get_db)):
    integ = db.scalar(select(Integration).where(Integration.workspace_id == ctx.workspace_id, Integration.provider == provider))
    if integ:
        db.delete(integ)
        audit_ctx(db, ctx, "integration.disconnected", "integration", provider)
        db.commit()


@router.get("/domain-check/{domain}")
def domain_check(domain: str, dkim_selector: str = "resend", ctx: WorkspaceContext = Depends(get_ws)):
    """Check SPF, DKIM and DMARC DNS records for a sending domain and explain what's missing."""
    import dns.exception
    import dns.resolver

    domain = domain.strip().lower().removeprefix("www.")
    if not domain or "." not in domain or len(domain) > 253:
        raise AppError("Enter a valid domain", code="invalid_domain")

    def txt(name: str) -> list[str]:
        try:
            return [b"".join(r.strings).decode(errors="replace") for r in dns.resolver.resolve(name, "TXT", lifetime=5)]
        except (dns.exception.DNSException, UnicodeError):
            return []

    spf = [t for t in txt(domain) if t.lower().startswith("v=spf1")]
    dmarc = [t for t in txt(f"_dmarc.{domain}") if t.lower().startswith("v=dmarc1")]
    dkim = [t for t in txt(f"{dkim_selector}._domainkey.{domain}") if "p=" in t]
    checks = [
        {"record": "SPF", "ok": bool(spf), "found": spf, "host": domain,
         "guidance": "Add a TXT record authorising your email provider, e.g. v=spf1 include:amazonses.com ~all "
                     "(use the include value your provider gives you). Only one SPF record is allowed."},
        {"record": "DKIM", "ok": bool(dkim), "found": dkim, "host": f"{dkim_selector}._domainkey.{domain}",
         "guidance": "Add the DKIM record(s) shown in your Resend/SES domain settings. The selector may differ."},
        {"record": "DMARC", "ok": bool(dmarc), "found": dmarc, "host": f"_dmarc.{domain}",
         "guidance": "Add a TXT record such as v=DMARC1; p=none; rua=mailto:dmarc@" + domain +
                     " and move to p=quarantine once SPF and DKIM pass."},
    ]
    if len(spf) > 1:
        checks[0]["ok"] = False
        checks[0]["guidance"] = "Multiple SPF records found — merge them into one."
    return {"domain": domain, "checks": checks, "all_ok": all(c["ok"] for c in checks),
            "advice": ["Use a dedicated sending subdomain or secondary domain for outbound.",
                       "Warm up new domains: start around 20/day and increase gradually.",
                       "Keep bounce rate under 2% and complaint rate under 0.1%."]}
