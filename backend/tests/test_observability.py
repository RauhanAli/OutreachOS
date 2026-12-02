"""Observability wiring that can fail silently: missing DB spans, credentials leaking into Sentry, queue backlog."""

from sqlalchemy import create_engine, text

from app.core import observability
from app.core.config import settings
from app.core.db import engine


def test_sqlalchemy_spans_are_emitted_on_installed_sqlalchemy():
    """Regression: the instrumentor's version check rejects SQLAlchemy 2.1 and then instruments nothing."""
    from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    eng = create_engine(engine.url)
    try:
        observability.instrument_sqlalchemy(eng, tracer_provider=provider)
        with eng.connect() as conn:
            conn.execute(text("select 1"))
    finally:
        SQLAlchemyInstrumentor().uninstrument()
        eng.dispose()
    spans = exporter.get_finished_spans()
    assert any(s.attributes.get("db.system") == "postgresql" and s.name.startswith("select") for s in spans), \
        [s.name for s in spans]


def test_sentry_scrubs_credential_headers():
    event = {"request": {"headers": {"Authorization": "Bearer x", "Stripe-Signature": "t=1", "X-Api-Key": "k",
                                     "Cookie": "session=1", "Accept": "application/json"}}}
    headers = observability._scrub(event, None)["request"]["headers"]
    assert {k for k, v in headers.items() if v == "[redacted]"} == {"Authorization", "Stripe-Signature", "X-Api-Key",
                                                                     "Cookie"}
    assert headers["Accept"] == "application/json"


def test_queue_backlog_alert(db, monkeypatch):
    from app.core.ratelimit import get_redis
    from app.services import monitoring

    r = get_redis()
    r.delete("celery")
    monkeypatch.setattr(settings, "alert_queue_backlog", 3)
    r.rpush("celery", "a", "b")
    assert "queue_backlog" not in {a.key for a in monitoring.evaluate(db)}
    r.rpush("celery", "c")
    alert = next(a for a in monitoring.evaluate(db) if a.key == "queue_backlog")
    assert alert.details == {"depth": 3}
    r.delete("celery")


def test_brave_invalid_key_422_is_classified_as_auth(monkeypatch):
    """Body captured from Brave's real response to an invalid key (live run 2026-12-02)."""
    import httpx
    import respx

    from app.integrations.search import providers
    from app.services import monitoring

    seen = []
    monkeypatch.setattr(monitoring, "record_provider_failure", lambda *a: seen.append(a))
    monkeypatch.setattr(settings, "brave_search_api_key", "platform-key")
    body = {"error": {"code": "SUBSCRIPTION_TOKEN_INVALID", "detail": "The provided subscription token is invalid.",
                      "meta": {"component": "authentication"}, "status": 422}, "type": "ErrorResponse"}
    with respx.mock:
        respx.get("https://api.search.brave.com/res/v1/web/search").mock(return_value=httpx.Response(422, json=body))
        assert providers.search_web("q", 1) == []
        respx.get("https://api.search.brave.com/res/v1/web/search").mock(
            return_value=httpx.Response(422, json={"error": {"code": "VALIDATION", "meta": {"component": "query"}}}))
        providers.search_web("q", 1)
    assert seen == [("brave", "search", "auth"), ("brave", "search", "rejected")]
