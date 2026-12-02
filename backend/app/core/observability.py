"""Optional observability: Sentry (errors, Celery task failures) and OpenTelemetry (traces). Both are no-ops unless
configured. Called once per API process and once per worker process (after fork)."""

import os

from fastapi import FastAPI

from app.core.config import settings
from app.core.logging import log

_otel_done = False


def _scrub(event, _hint):
    """Never ship credentials to Sentry, even if one ends up in a local variable or header."""
    request = event.get("request") or {}
    headers = request.get("headers") or {}
    for h in list(headers):
        if h.lower() in ("authorization", "cookie", "x-api-key", "stripe-signature", "svix-signature"):
            headers[h] = "[redacted]"
    return event


def instrument_sqlalchemy(engine, tracer_provider=None) -> None:
    """The instrumentor's declared range stops at SQLAlchemy < 2.1, and with the check on it logs a warning and
    instruments nothing, so DB spans silently disappear. Its hooks work on 2.1 (tests/test_observability.py proves
    spans are emitted); it needs `greenlet`, which SQLAlchemy 2.1 no longer installs by default."""
    from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor

    SQLAlchemyInstrumentor().instrument(engine=engine, tracer_provider=tracer_provider, skip_dep_check=True)


def setup_observability(app: FastAPI | None = None, *, celery: bool = False) -> None:
    global _otel_done
    service = settings.otel_service_name or ("outreachos-worker" if celery else "outreachos-api")
    release = os.getenv("GIT_SHA") or os.getenv("RAILWAY_GIT_COMMIT_SHA") or os.getenv("VERCEL_GIT_COMMIT_SHA")

    if settings.sentry_dsn:
        import sentry_sdk
        from sentry_sdk.integrations.celery import CeleryIntegration
        from sentry_sdk.integrations.fastapi import FastApiIntegration

        sentry_sdk.init(
            dsn=settings.sentry_dsn, environment=settings.app_env, release=release,
            traces_sample_rate=settings.sentry_traces_sample_rate, send_default_pii=False, before_send=_scrub,
            # monitor_beat_tasks: Sentry Crons check-ins for beat-scheduled tasks, so a stopped beat raises an issue.
            integrations=[FastApiIntegration(), CeleryIntegration(monitor_beat_tasks=True)],
        )
        sentry_sdk.set_tag("service", service)
        log.info("sentry_enabled", service=service)

    if settings.otel_exporter_otlp_endpoint and not _otel_done:
        from opentelemetry import trace
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.instrumentation.botocore import BotocoreInstrumentor
        from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor

        from app.core.db import engine

        provider = TracerProvider(resource=Resource.create({
            "service.name": service, "deployment.environment": settings.app_env, "service.version": release or "dev"}))
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=f"{settings.otel_exporter_otlp_endpoint}/v1/traces")))
        trace.set_tracer_provider(provider)
        if app is not None:
            from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

            FastAPIInstrumentor.instrument_app(app, excluded_urls="healthz,readyz")
        if celery:
            from opentelemetry.instrumentation.celery import CeleryInstrumentor

            CeleryInstrumentor().instrument()
        instrument_sqlalchemy(engine)
        # Outbound provider calls (Anthropic, Apollo, Resend, Stripe, search via httpx; SES via botocore) as spans.
        HTTPXClientInstrumentor().instrument()
        BotocoreInstrumentor().instrument()
        _otel_done = True
        log.info("otel_enabled", endpoint=settings.otel_exporter_otlp_endpoint, service=service)
