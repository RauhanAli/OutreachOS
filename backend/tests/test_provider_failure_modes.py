"""Rate limits, retries, timeouts and outages for each provider adapter (B6). These can't be provoked safely against
the real APIs (rate limits would hammer a shared account; outages can't be induced), so they are covered here with
mocked responses. The live harness (`python -m app.live`) verifies the auth and timeout paths for real.

Each test also checks the failure `kind` recorded for monitoring, since that decides whether someone is paged."""

from types import SimpleNamespace

import anthropic
import httpx
import pytest
import respx
import stripe
from botocore.exceptions import ClientError, ConnectTimeoutError

from app.core.config import settings
from app.integrations.email.transports import OutboundEmail, ResendTransport, SESTransport, TransportError
from app.integrations.leads.apollo import ApolloProvider
from app.integrations.leads.base import ProviderError
from app.services import monitoring

APOLLO = "https://api.apollo.io/api/v1/mixed_people/api_search"
RESEND = "https://api.resend.com/emails"


@pytest.fixture
def recorded(monkeypatch):
    seen = []
    monkeypatch.setattr(monitoring, "record_provider_failure", lambda *a: seen.append(a))
    return seen


@pytest.fixture
def no_sleep(monkeypatch):
    sleeps = []
    monkeypatch.setattr("app.integrations.leads.apollo.time.sleep", sleeps.append)
    return sleeps


# --- Apollo ---------------------------------------------------------------------------------------------------

@respx.mock
def test_apollo_retries_429_honouring_retry_after_then_succeeds(no_sleep, recorded):
    route = respx.post(APOLLO).mock(side_effect=[
        httpx.Response(429, headers={"retry-after": "3"}), httpx.Response(503), httpx.Response(200, json={"people": []})])
    ApolloProvider("k").verify()
    assert route.call_count == 3 and no_sleep == [3.0, 2.0] and recorded == []


@respx.mock
def test_apollo_retry_after_is_capped(no_sleep, recorded):
    respx.post(APOLLO).mock(side_effect=[httpx.Response(429, headers={"retry-after": "3600"}),
                                         httpx.Response(200, json={})])
    ApolloProvider("k").verify()
    assert no_sleep == [30]


@respx.mock
def test_apollo_sustained_outage_fails_as_transient(no_sleep, recorded):
    respx.post(APOLLO).mock(return_value=httpx.Response(503))
    with pytest.raises(ProviderError, match="Apollo error 503"):
        ApolloProvider("k").verify()
    assert recorded == [("apollo", "mixed_people_api_search", "transient")]


@respx.mock
def test_apollo_timeout_and_workspace_key_failures(recorded):
    respx.post(APOLLO).mock(side_effect=httpx.ReadTimeout("slow"))
    with pytest.raises(ProviderError, match="timed out"):
        ApolloProvider("k").verify()
    respx.post(APOLLO).mock(return_value=httpx.Response(401))
    with pytest.raises(ProviderError, match="rejected the API key"):
        ApolloProvider("customer-key", platform_key=False).verify()
    # A customer's own bad key is their problem, not a platform alert.
    assert recorded == [("apollo", "mixed_people_api_search", "transient"),
                        ("apollo", "mixed_people_api_search", "tenant")]


# --- Resend sending -------------------------------------------------------------------------------------------

def _email():
    return OutboundEmail(from_email="a@mail.acme.io", from_name="A", to="pat@example.com", subject="s", text="t",
                         headers={}, idempotency_key="msg-1")


@pytest.mark.parametrize("status,body,kind,permanent", [
    (429, {"name": "rate_limit_exceeded", "message": "Too many requests"}, "transient", False),
    (500, {"name": "internal_server_error", "message": "oops"}, "transient", False),
    (401, {"name": "missing_api_key", "message": "Missing API key"}, "auth", False),
    (403, {"name": "invalid_api_key", "message": "API key is invalid"}, "auth", False),
    (422, {"name": "validation_error", "message": "Invalid `to` field"}, "rejected", True),
])
@respx.mock
def test_resend_send_failures_are_classified(status, body, kind, permanent):
    respx.post(RESEND).mock(return_value=httpx.Response(status, json=body))
    with pytest.raises(TransportError) as e:
        ResendTransport("re_x").send(_email())
    assert (e.value.kind, e.value.permanent) == (kind, permanent)


@respx.mock
def test_resend_send_timeout_is_retryable_and_sends_idempotency_key():
    route = respx.post(RESEND).mock(side_effect=httpx.ConnectTimeout("t"))
    with pytest.raises(TransportError) as e:
        ResendTransport("re_x").send(_email())
    assert e.value.kind == "transient" and not e.value.permanent
    assert route.calls[0].request.headers["Idempotency-Key"] == "msg-1"  # a retry can't double-send for 24 h


# --- SES sending ----------------------------------------------------------------------------------------------

def _ses(exc):
    t = SESTransport.__new__(SESTransport)

    def send_email(**_):
        raise exc

    t.client, t.configuration_set = SimpleNamespace(send_email=send_email), None
    return t


def _client_error(code, status=400):
    return ClientError({"Error": {"Code": code, "Message": code}, "ResponseMetadata": {"HTTPStatusCode": status}},
                       "SendEmail")


@pytest.mark.parametrize("exc,kind,permanent", [
    (_client_error("TooManyRequestsException", 429), "transient", False),
    (_client_error("LimitExceededException"), "transient", False),
    (_client_error("AccessDeniedException", 403), "auth", False),
    (_client_error("AccountSendingPausedException"), "config", False),
    (_client_error("MessageRejected"), "rejected", True),
    (ConnectTimeoutError(endpoint_url="https://email.us-east-1.amazonaws.com"), "transient", False),
])
def test_ses_send_failures_are_classified(exc, kind, permanent):
    with pytest.raises(TransportError) as e:
        _ses(exc).send(_email())
    assert (e.value.kind, e.value.permanent) == (kind, permanent)


# --- Search ---------------------------------------------------------------------------------------------------

@respx.mock
def test_search_timeout_and_outage_degrade_to_no_results(monkeypatch, recorded):
    from app.integrations.search.providers import search_web

    monkeypatch.setattr(settings, "brave_search_api_key", "k")
    route = respx.get("https://api.search.brave.com/res/v1/web/search")
    route.mock(side_effect=httpx.ReadTimeout("slow"))
    assert search_web("q") == []
    route.mock(return_value=httpx.Response(503))
    assert search_web("q") == []
    route.mock(return_value=httpx.Response(429))
    assert search_web("q") == []
    assert recorded == [("brave", "search", "transient")] * 3


# --- Stripe ---------------------------------------------------------------------------------------------------

@pytest.fixture
def stripe_env(monkeypatch):
    for plan in ("starter", "growth", "agency"):
        monkeypatch.setattr(settings, f"stripe_price_{plan}", f"price_{plan}")

@pytest.mark.parametrize("exc,code,kind", [
    (stripe.RateLimitError("slow down", http_status=429), "billing_unavailable", "transient"),
    (stripe.APIConnectionError("network"), "billing_unavailable", "transient"),
    (stripe.APIError("boom", http_status=500), "billing_unavailable", "transient"),
    (stripe.InvalidRequestError("No such price", param="price", http_status=400), "billing_error", "rejected"),
])
def test_stripe_failures_are_safe_and_classified(client, user_a, monkeypatch, recorded, stripe_env, exc, code,
                                                 kind):
    from app.services import billing

    class Boom:
        class v1:  # noqa: N801
            class customers:  # noqa: N801
                @staticmethod
                def create(**_):
                    raise exc

    monkeypatch.setattr(settings, "stripe_secret_key", "sk_test_x")
    monkeypatch.setattr(billing, "_client", lambda: Boom())
    r = client.post("/api/v1/billing/checkout", json={"plan": "growth"})
    assert r.status_code == 400 and r.json()["detail"]["code"] == code
    assert recorded == [("stripe", "customer_create", kind)]


def test_stripe_client_retries_network_errors(monkeypatch):
    from app.services import billing

    monkeypatch.setattr(settings, "stripe_secret_key", "sk_test_x")
    assert billing._client()._requestor._options.max_network_retries == 2


# --- Anthropic ------------------------------------------------------------------------------------------------

def _status_error(cls, status):
    req = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    return cls("err", response=httpx.Response(status, request=req), body=None)


@pytest.mark.parametrize("exc,message,kind", [
    (_status_error(anthropic.RateLimitError, 429), "Rate limited", "transient"),
    (_status_error(anthropic.InternalServerError, 529), "Anthropic error 529", "transient"),
    (_status_error(anthropic.AuthenticationError, 401), "credentials rejected", "auth"),
    (anthropic.APITimeoutError(request=httpx.Request("POST", "https://api.anthropic.com")), "Could not reach", "transient"),
])
def test_anthropic_failures_after_sdk_retries(monkeypatch, user_a, db, recorded, exc, message, kind):
    """The SDK itself retries 429/5xx/timeouts (max_retries); what reaches run_agent is the final failure."""
    from app.agents import llm
    from tests.test_webhooks_and_agents import REPLY_AGENT, REPLY_IN, _live, _ws

    _live(monkeypatch, [exc])
    with pytest.raises(llm.AgentError, match=message):
        llm.run_agent(db, _ws(db, user_a).id, REPLY_AGENT, REPLY_IN)
    assert recorded == [("anthropic", "messages", kind)]


def test_anthropic_client_is_configured_to_retry(monkeypatch):
    from app.agents import llm

    monkeypatch.setattr(llm, "_client", None)
    monkeypatch.setattr(settings, "anthropic_api_key", "sk-ant-test")
    c = llm.get_client()
    assert c.max_retries == 3 and c.timeout == settings.agent_timeout_seconds
