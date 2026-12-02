"""Application settings. Every secret and external credential comes from the environment."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", env_ignore_empty=True)

    app_env: Literal["development", "test", "staging", "production"] = "development"
    app_name: str = "OutreachOS"
    app_base_url: str = "http://localhost:3000"  # public URL of the web app (links in emails)
    api_base_url: str = "http://localhost:8000"  # public URL of the API (unsubscribe endpoint)
    cors_origins: list[str] = ["http://localhost:3000"]

    database_url: str = "postgresql+psycopg://outreachos:outreachos@localhost:5434/outreachos"
    redis_url: str = "redis://localhost:6380/0"

    # Security
    secret_key: str = Field(default="dev-insecure-change-me-dev-insecure-change-me", min_length=32)
    encryption_key: str | None = None  # Fernet key for integration secrets; derived from secret_key if unset (dev only)
    access_token_ttl_minutes: int = 15
    refresh_token_ttl_days: int = 30
    cookie_secure: bool = False
    cookie_domain: str | None = None
    # Number of reverse proxies in front of the API that append to X-Forwarded-For (e.g. Next.js rewrite = 1,
    # Next.js on Vercel -> Railway edge = 2). 0 = ignore the header and use the socket peer. The client IP is read
    # this many entries from the RIGHT, so a client-supplied X-Forwarded-For cannot spoof rate-limit keys.
    trusted_proxy_count: int = Field(default=0, ge=0, le=5)

    # AI
    anthropic_api_key: str | None = None
    anthropic_model: str = "claude-opus-5-5"
    anthropic_effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium"
    agent_timeout_seconds: float = 180.0
    allow_simulated_ai: bool | None = None  # default: True only in development/test
    langfuse_public_key: str | None = None
    langfuse_secret_key: str | None = None
    langfuse_host: str | None = None

    # Lead data / research
    apollo_api_key: str | None = None
    brave_search_api_key: str | None = None
    tavily_api_key: str | None = None
    allow_demo_data: bool | None = None  # default: True only in development/test
    fetch_max_bytes: int = 2_000_000
    fetch_timeout_seconds: float = 12.0

    # Email
    email_transport: Literal["dev_sink", "resend", "ses"] = "dev_sink"
    resend_api_key: str | None = None
    resend_webhook_secret: str | None = None
    aws_region: str = "us-east-1"
    ses_configuration_set: str | None = None
    resend_domain_region: str | None = None  # region for new Resend domains (us-east-1, eu-west-1, ...)
    ses_sns_topic_arn: str | None = None  # the only SNS topic whose notifications /webhooks/ses accepts
    inbound_webhook_secret: str | None = None
    message_id_domain: str = "outreachos.local"
    # Comma-separated domains tenants may never register (plus their sub/parent domains). MESSAGE_ID_DOMAIN is
    # always reserved; add any other domain the platform sends from.
    reserved_sending_domains: str = ""

    # Billing
    stripe_secret_key: str | None = None
    stripe_webhook_secret: str | None = None
    stripe_price_starter: str | None = None
    stripe_price_growth: str | None = None
    stripe_price_agency: str | None = None
    plans_json: str | None = None
    trial_days: int = 14

    # Observability
    sentry_dsn: str | None = None
    otel_exporter_otlp_endpoint: str | None = None
    log_level: str = "INFO"
    otel_service_name: str | None = None  # defaults to outreachos-api / outreachos-worker
    sentry_traces_sample_rate: float = 0.1

    # Alerting (services/monitoring.py). Alerts go to logs, Sentry (if configured) and this webhook (Slack-compatible).
    alert_webhook_url: str | None = None
    alert_cooldown_minutes: int = 60
    alert_provider_error_threshold: int = 3  # actionable (auth/rejected) provider failures per ~hour
    alert_provider_transient_threshold: int = 20
    alert_task_failure_threshold: int = 5
    alert_job_failure_threshold: int = 5
    alert_queue_backlog: int = 500  # pending Celery tasks before a "workers are behind" alert
    alert_min_sends_for_rate: int = 100  # don't compute bounce/complaint rates on tiny samples
    alert_bounce_rate_warning: float = 0.03
    alert_bounce_rate_critical: float = 0.05
    alert_complaint_rate_warning: float = 0.001
    alert_complaint_rate_critical: float = 0.003
    alert_ai_daily_budget_usd: float = 0.0  # 0 disables the spend alert
    alert_ai_failure_rate: float = 0.2
    alert_db_latency_ms: int = 500
    worker_heartbeat_max_age_seconds: int = 900
    log_json: bool = True

    @property
    def is_dev(self) -> bool:
        return self.app_env in ("development", "test")

    @property
    def simulated_ai_allowed(self) -> bool:
        return self.allow_simulated_ai if self.allow_simulated_ai is not None else self.is_dev

    @property
    def demo_data_allowed(self) -> bool:
        return self.allow_demo_data if self.allow_demo_data is not None else self.is_dev

    @model_validator(mode="after")
    def _production_guards(self) -> "Settings":
        if self.app_env == "production":
            if self.secret_key.startswith("dev-insecure"):
                raise ValueError("SECRET_KEY must be set in production")
            if not self.encryption_key:
                raise ValueError("ENCRYPTION_KEY must be set in production")
            if self.email_transport == "dev_sink":
                raise ValueError("EMAIL_TRANSPORT=dev_sink is not allowed in production")
            if self.email_transport == "ses" and not self.ses_sns_topic_arn:
                raise ValueError("SES_SNS_TOPIC_ARN must be set in production so bounce/complaint webhooks are accepted")
            self.cookie_secure = True
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
