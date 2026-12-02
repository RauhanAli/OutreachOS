"""Per-provider live checks. Each check exercises the application's own adapter/error mapping where one exists, so
a pass proves our code works against the real API, not just that the provider is up.

Deliberately NOT done live: provoking real rate limits (would hammer a shared account and can get keys flagged) and
real provider outages (can't be induced). Those paths are covered by mocked tests; the live checks record the
provider's rate-limit headers and verify our timeout handling with a real (deliberately too short) timeout.
"""

import os
import time

import httpx

from app.core.config import settings
from app.live import Manual, Skip, check

BOGUS = "invalid-live-check-0000000000"


def _need(value, name: str):
    if not value:
        raise Skip(f"{name} is not configured.")
    return value


def _ratelimit_headers(headers) -> dict:
    return {k: v for k, v in headers.items() if "ratelimit" in k.lower() or "rate-limit" in k.lower()
            or k.lower() == "retry-after"}


# --- Anthropic ----------------------------------------------------------------------------------------------

class _forced_live:
    """run_agent falls back to the simulator when no key is configured, which would make the failure-path checks
    pass without calling Anthropic. Force live mode with the given client for the duration of the check."""

    def __init__(self, client):
        self.client = client

    def __enter__(self):
        from app.agents import llm

        self.saved = (llm._client, settings.anthropic_api_key)
        llm._client = self.client
        settings.anthropic_api_key = settings.anthropic_api_key or "sk-ant-" + BOGUS
        return self

    def __exit__(self, *exc):
        from app.agents import llm

        llm._client, settings.anthropic_api_key = self.saved


def _anthropic(**kw):
    import anthropic

    return anthropic.Anthropic(api_key=kw.pop("api_key", settings.anthropic_api_key), **kw)


@check("anthropic", "auth_and_connectivity")
def anthropic_auth():
    _need(settings.anthropic_api_key, "ANTHROPIC_API_KEY")
    raw = _anthropic(max_retries=0).models.with_raw_response.retrieve(settings.anthropic_model)
    m = raw.parse()
    return {"detail": f"{m.id} reachable", "model": m.id, "max_input_tokens": getattr(m, "max_input_tokens", None),
            "request_id": raw.headers.get("request-id"), "ratelimit_headers": _ratelimit_headers(raw.headers)}


@check("anthropic", "invalid_credentials_mapped")
def anthropic_invalid():
    """Real 401 through run_agent: must fail fast as a credentials error, not be retried or crash."""
    from app.agents import llm
    from app.agents.definitions import REPLY_AGENT

    with _forced_live(_anthropic(api_key="sk-ant-" + BOGUS, max_retries=0)):
        try:
            llm.run_agent(None, None, REPLY_AGENT, _reply_input("Please remove me."))
        except llm.AgentError as exc:
            assert "credentials rejected" in exc.message, exc.message
            return {"detail": "real 401 → AgentError 'credentials rejected' (no retry)", "error": exc.message}
    raise AssertionError("an invalid key was accepted")


@check("anthropic", "timeout_mapped")
def anthropic_timeout():
    from app.agents import llm
    from app.agents.definitions import REPLY_AGENT

    # A 1 ms timeout fires before authentication, so this needs no valid key.
    key = settings.anthropic_api_key or "sk-ant-" + BOGUS
    with _forced_live(_anthropic(api_key=key, timeout=0.001, max_retries=0)):
        try:
            llm.run_agent(None, None, REPLY_AGENT, _reply_input("Sounds good"))
        except llm.AgentError as exc:
            assert "timeout" in exc.message.lower(), exc.message
            return {"detail": "client timeout → AgentError 'Could not reach Anthropic (timeout/connection)'",
                    "error": exc.message}
    raise AssertionError("a 1 ms timeout did not time out")


def _reply_input(text: str):
    from app.agents.definitions import ReplyInput

    return ReplyInput(seller_profile={"company_name": "Live Check Co", "offer": "warehouse analytics"},
                      original_subject="Cutting pick errors at your DCs",
                      original_body="Hi Pat, we help 3PLs reduce pick errors. Worth a short call?",
                      reply_text=text, contact_name="Pat", sender_name="Sam")


@check("anthropic", "agent_call_and_cost_tracking", spends=True)
def anthropic_agent_call():
    """Two real reply-classification calls through run_agent (production prompt, schema, effort, fallback beta).
    Verifies output validation, request id capture, and that recorded cost matches the published rates for the
    model that served the request. The second call shows whether the system-prompt cache is hit."""
    from app.agents.definitions import REPLY_AGENT
    from app.agents.llm import PRICING, run_agent

    _need(settings.anthropic_api_key, "ANTHROPIC_API_KEY")
    runs = []
    for text in ("Could you send a few times for a 20-minute call next week?", "Please take me off your list."):
        res = run_agent(None, None, REPLY_AGENT, _reply_input(text))
        r = res.run
        inp, out, cache = PRICING[r.model]
        floor = round((r.input_tokens * inp + r.output_tokens * out + r.cache_read_tokens * cache) / 1e6, 6)
        # Recorded cost = floor + cache writes (1.25x input). It can never be below the floor.
        assert r.cost_usd + 1e-9 >= floor, (r.cost_usd, floor)
        runs.append({"category": res.output.category, "confidence": res.output.confidence, "model": r.model,
                     "request_id": r.request_id, "attempts": r.attempts, "latency_ms": r.latency_ms,
                     "input_tokens": r.input_tokens, "output_tokens": r.output_tokens,
                     "cache_read_tokens": r.cache_read_tokens, "cost_usd": r.cost_usd,
                     "cost_without_cache_writes_usd": floor})
    assert runs[0]["request_id"] and runs[1]["request_id"]
    return {"detail": f"categories: {runs[0]['category']}, {runs[1]['category']}; "
                      f"total ${runs[0]['cost_usd'] + runs[1]['cost_usd']:.4f}", "runs": runs}


@check("anthropic", "rate_limit_live")
def anthropic_rate_limit():
    raise Manual("Not provoked deliberately. The SDK retries 429/5xx (max_retries=3, honouring retry-after); "
                 "run_agent then fails with 'Rate limited by Anthropic after retries' (mocked test). Live headers are "
                 "recorded by auth_and_connectivity.")


# --- Apollo -------------------------------------------------------------------------------------------------

APOLLO = "https://api.apollo.io/api/v1"


@check("apollo", "auth_and_connectivity")
def apollo_auth():
    key = _need(settings.apollo_api_key, "APOLLO_API_KEY")
    r = httpx.get(f"{APOLLO}/auth/health", headers={"x-api-key": key}, timeout=20)
    body = r.json()
    assert r.status_code == 200 and body.get("is_logged_in"), (r.status_code, body)
    return {"detail": "is_logged_in", "status": r.status_code, "ratelimit_headers": _ratelimit_headers(r.headers)}


@check("apollo", "invalid_credentials_mapped")
def apollo_invalid():
    from app.integrations.leads.apollo import ApolloProvider
    from app.integrations.leads.base import ProviderError

    try:
        ApolloProvider(BOGUS).verify()
    except ProviderError as exc:
        assert "rejected the API key" in str(exc) or "not permitted" in str(exc), str(exc)
        return {"detail": str(exc)}
    raise AssertionError("an invalid Apollo key was accepted")


@check("apollo", "timeout_mapped")
def apollo_timeout():
    from app.integrations.leads.apollo import ApolloProvider
    from app.integrations.leads.base import ProviderError

    key = settings.apollo_api_key or BOGUS  # times out before authentication
    try:
        ApolloProvider(key, client=httpx.Client(timeout=0.001)).verify()
    except ProviderError as exc:
        assert "timed out" in str(exc) or "unreachable" in str(exc), str(exc)
        return {"detail": str(exc)}
    raise AssertionError("a 1 ms timeout did not time out")


@check("apollo", "people_search", spends=True)
def apollo_search():
    """People API Search via the adapter. Apollo documents this endpoint as credit-free, but it is rate limited
    and plan-gated, so it is behind --spend. Enrichment (which consumes credits) is not called."""
    from app.integrations.leads.apollo import ApolloProvider

    key = _need(settings.apollo_api_key, "APOLLO_API_KEY")
    data = ApolloProvider(key)._post("/mixed_people/api_search", params=[
        ("per_page", 5), ("page", 1), ("person_titles[]", "head of operations"),
        ("organization_locations[]", "united states")])
    people = data.get("people") or []
    return {"detail": f"{len(people)} people returned", "total_entries": (data.get("pagination") or {}).get("total_entries"),
            "fields_on_first": sorted((people[0] if people else {}).keys())[:40]}


# --- Resend -------------------------------------------------------------------------------------------------

@check("resend", "auth_and_connectivity")
def resend_auth():
    key = _need(settings.resend_api_key, "RESEND_API_KEY")
    r = httpx.get("https://api.resend.com/domains", headers={"Authorization": f"Bearer {key}"}, timeout=20)
    if r.status_code != 200:
        from app.integrations.email.domains import ResendDomains

        err = ResendDomains.classify(r.status_code, r)
        raise AssertionError(f"{r.status_code} ({err.kind}): {err.message}")
    return {"detail": f"full-access key OK; {len(r.json().get('data') or [])} domains in account",
            "ratelimit_headers": _ratelimit_headers(r.headers)}


@check("resend", "invalid_credentials_mapped")
def resend_invalid():
    from app.integrations.email.domains import DomainProviderError, ResendDomains

    try:
        ResendDomains("re_" + BOGUS).get("00000000-0000-0000-0000-000000000000", "example.com")
    except DomainProviderError as exc:
        assert exc.kind == "auth", (exc.kind, exc.message)
        return {"detail": f"kind={exc.kind}: {exc.message}"}
    raise AssertionError("an invalid Resend key was accepted")


@check("resend", "timeout_mapped")
def resend_timeout():
    from app.integrations.email.domains import DomainProviderError, ResendDomains

    key = settings.resend_api_key or "re_" + BOGUS  # times out before authentication
    try:
        ResendDomains(key, client=httpx.Client(timeout=0.001))._call("GET", "/domains")
    except DomainProviderError as exc:
        assert exc.transient, exc.message
        return {"detail": f"transient: {exc.message}"}
    raise AssertionError("a 1 ms timeout did not time out")


# --- Amazon SES ---------------------------------------------------------------------------------------------

def _aws_configured() -> bool:
    return bool(os.getenv("AWS_ACCESS_KEY_ID") or os.getenv("AWS_PROFILE") or os.getenv("AWS_WEB_IDENTITY_TOKEN_FILE")
                or os.path.exists(os.path.expanduser("~/.aws/credentials")))


@check("ses", "auth_and_account")
def ses_auth():
    if not _aws_configured():
        raise Skip("No AWS credentials found (env, profile or web identity).")
    import boto3

    acct = boto3.client("sesv2", region_name=settings.aws_region).get_account()
    q = acct.get("SendQuota") or {}
    return {"detail": ("production access" if acct.get("ProductionAccessEnabled") else "SANDBOX (can only send to "
                       "verified addresses)") + f", sending {'enabled' if acct.get('SendingEnabled') else 'DISABLED'}",
            "region": settings.aws_region, "production_access": acct.get("ProductionAccessEnabled"),
            "sending_enabled": acct.get("SendingEnabled"), "max_24h": q.get("Max24HourSend"),
            "sent_last_24h": q.get("SentLast24Hours"), "max_rate": q.get("MaxSendRate"),
            "enforcement_status": acct.get("EnforcementStatus"),
            "suppression_reasons": (acct.get("SuppressionAttributes") or {}).get("SuppressedReasons")}


@check("ses", "invalid_credentials_mapped")
def ses_invalid():
    import boto3

    from app.integrations.email.domains import DomainProviderError, SESDomains

    client = boto3.client("sesv2", region_name=settings.aws_region, aws_access_key_id="AKIA" + "X" * 16,
                          aws_secret_access_key=BOGUS)
    try:
        SESDomains(settings.aws_region, client=client).get("example.com", "example.com")
    except DomainProviderError as exc:
        assert exc.kind == "auth", (exc.kind, exc.message)
        return {"detail": f"kind={exc.kind}: {exc.message}"}
    raise AssertionError("invalid AWS credentials were accepted")


@check("ses", "timeout_mapped")
def ses_timeout():
    import boto3
    from botocore.config import Config

    from app.integrations.email.domains import DomainProviderError, SESDomains

    creds = {} if _aws_configured() else {"aws_access_key_id": "AKIA" + "X" * 16, "aws_secret_access_key": BOGUS}
    client = boto3.client("sesv2", region_name=settings.aws_region, **creds,
                          config=Config(connect_timeout=0.001, read_timeout=0.001, retries={"max_attempts": 0}))
    try:
        SESDomains(settings.aws_region, client=client).get("example.com", "example.com")
    except DomainProviderError as exc:
        assert exc.transient, exc.message
        return {"detail": f"transient: {exc.message}"}
    raise AssertionError("a 1 ms timeout did not time out")


@check("ses", "sns_topic_pinned")
def ses_topic():
    arn = _need(settings.ses_sns_topic_arn, "SES_SNS_TOPIC_ARN")
    if not _aws_configured():
        raise Skip("No AWS credentials found.")
    import boto3

    region = arn.split(":")[3]
    attrs = boto3.client("sns", region_name=region).get_topic_attributes(TopicArn=arn)["Attributes"]
    return {"detail": f"topic exists, {attrs.get('SubscriptionsConfirmed')} confirmed subscriptions",
            "subscriptions_confirmed": attrs.get("SubscriptionsConfirmed"),
            "subscriptions_pending": attrs.get("SubscriptionsPending")}


# --- Stripe (test mode only) --------------------------------------------------------------------------------

def _stripe_key() -> str:
    key = _need(settings.stripe_secret_key, "STRIPE_SECRET_KEY")
    if not key.startswith(("sk_test_", "rk_test_")):
        raise Skip("Refusing to run: STRIPE_SECRET_KEY is not a test-mode key.")
    return key


@check("stripe", "auth_and_test_mode")
def stripe_auth():
    import stripe

    bal = stripe.StripeClient(_stripe_key()).v1.balance.retrieve()
    assert bal.livemode is False
    return {"detail": "test-mode key accepted", "livemode": bal.livemode}


@check("stripe", "prices_configured")
def stripe_prices():
    import stripe

    client = stripe.StripeClient(_stripe_key())
    out = {}
    for plan in ("starter", "growth", "agency"):
        pid = getattr(settings, f"stripe_price_{plan}")
        if not pid:
            out[plan] = "not set"
            continue
        p = client.v1.prices.retrieve(pid)
        assert p.active and p.recurring and not p.livemode, (plan, p.active, p.recurring)
        out[plan] = {"id": p.id, "unit_amount": p.unit_amount, "currency": p.currency, "interval": p.recurring.interval}
    if all(v == "not set" for v in out.values()):
        raise Skip("No STRIPE_PRICE_* configured.")
    return {"detail": "configured prices exist, are active, recurring and test-mode", "prices": out}


@check("stripe", "webhook_endpoint_registered")
def stripe_webhook_endpoint():
    import stripe

    client = stripe.StripeClient(_stripe_key())
    url = f"{settings.api_base_url.rstrip('/')}/api/v1/webhooks/stripe"
    eps = [e for e in client.v1.webhook_endpoints.list(params={"limit": 100}).data if e.url == url]
    if not eps:
        raise Manual(f"No webhook endpoint for {url}. Register it (DEPLOYMENT.md) or use `stripe listen` locally.")
    needed = {"checkout.session.completed", "customer.subscription.created", "customer.subscription.updated",
              "customer.subscription.deleted", "invoice.paid", "invoice.payment_failed"}
    missing = needed - set(eps[0].enabled_events) if "*" not in eps[0].enabled_events else set()
    assert not missing, f"endpoint missing events: {sorted(missing)}"
    return {"detail": f"{url} registered ({eps[0].status})", "api_version": eps[0].api_version}


@check("stripe", "invalid_credentials_mapped")
def stripe_invalid():
    import stripe

    try:
        stripe.StripeClient("sk_test_" + BOGUS).v1.balance.retrieve()
    except stripe.AuthenticationError as exc:
        return {"detail": f"AuthenticationError ({exc.http_status})"}
    raise AssertionError("an invalid Stripe key was accepted")


@check("stripe", "subscription_lifecycle")
def stripe_lifecycle():
    from app.live.stripe_flow import run_lifecycle

    _stripe_key()
    return run_lifecycle()


@check("stripe", "hosted_checkout_completion")
def stripe_checkout():
    raise Manual("Completing Checkout needs a browser: sign in to the app in test mode, Billing → choose a plan, pay "
                 "with 4242 4242 4242 4242 (any future date/CVC). Then confirm the plan in the app and the "
                 "checkout.session.completed delivery in the Stripe dashboard.")


# --- Search -------------------------------------------------------------------------------------------------

def _search_provider():
    if settings.brave_search_api_key:
        return "brave", settings.brave_search_api_key
    if settings.tavily_api_key:
        return "tavily", settings.tavily_api_key
    raise Skip("Neither BRAVE_SEARCH_API_KEY nor TAVILY_API_KEY is configured.")


@check("search", "query", spends=True)
def search_query():
    from app.integrations.search.providers import brave_search, tavily_search

    name, key = _search_provider()
    started = time.perf_counter()
    hits = (brave_search if name == "brave" else tavily_search)(key, "warehouse management software 3PL", 3)
    assert hits and hits[0].url.startswith("http"), hits
    return {"detail": f"{name}: {len(hits)} results", "provider": name,
            "latency_ms": int((time.perf_counter() - started) * 1000), "first_url": hits[0].url}


@check("search", "invalid_credentials_mapped")
def search_invalid():
    """A rejected platform key must degrade to 'no results' (research continues on the website alone), not crash,
    and be recorded as an `auth` failure so it pages someone."""
    from app.integrations.search import providers
    from app.services import monitoring

    try:
        name, _ = _search_provider()
    except Skip:
        name = "brave"  # no platform key: exercise Brave's real rejection with an invalid key
    attr = "brave_search_api_key" if name == "brave" else "tavily_api_key"
    other = "tavily_api_key" if name == "brave" else "brave_search_api_key"
    saved = (getattr(settings, attr), getattr(settings, other), monitoring.record_provider_failure)
    seen = []
    setattr(settings, attr, BOGUS)
    setattr(settings, other, None)
    monitoring.record_provider_failure = lambda *a: seen.append(a)
    try:
        hits = providers.search_web("test", 1)
    finally:
        setattr(settings, attr, saved[0])
        setattr(settings, other, saved[1])
        monitoring.record_provider_failure = saved[2]
    assert hits == [], hits
    assert seen == [(name, "search", "auth")], seen
    return {"detail": f"{name}: invalid platform key → empty result, recorded as kind=auth"}
