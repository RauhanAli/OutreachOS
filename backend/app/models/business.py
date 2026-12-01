import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, IdMixin, TimestampMixin
from app.models.base import WorkspaceScoped


class BusinessProfile(IdMixin, TimestampMixin, WorkspaceScoped, Base):
    __tablename__ = "business_profiles"
    __table_args__ = (UniqueConstraint("workspace_id"),)
    website_url: Mapped[str] = mapped_column(String(500))
    user_description: Mapped[str] = mapped_column(Text, default="")
    user_products: Mapped[str] = mapped_column(Text, default="")
    user_target_market: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="draft")

    overview: Mapped[str] = mapped_column(Text, default="")
    value_proposition: Mapped[str] = mapped_column(Text, default="")
    products_services: Mapped[list] = mapped_column(JSONB, default=list)  # [{name, description}]
    target_industries: Mapped[list[str]] = mapped_column(ARRAY(String), default=list)
    customer_types: Mapped[list[str]] = mapped_column(ARRAY(String), default=list)
    positioning: Mapped[str] = mapped_column(Text, default="")
    differentiators: Mapped[list[str]] = mapped_column(ARRAY(String), default=list)
    customer_pain_points: Mapped[list[str]] = mapped_column(ARRAY(String), default=list)
    sources: Mapped[list] = mapped_column(JSONB, default=list)  # [{url, title, fetched_at}]
    simulated: Mapped[bool] = mapped_column(Boolean, default=False)
    error: Mapped[str | None] = mapped_column(Text)
    last_agent_run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approved_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))


class ICP(IdMixin, TimestampMixin, WorkspaceScoped, Base):
    __tablename__ = "icps"
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="draft")
    industries: Mapped[list[str]] = mapped_column(ARRAY(String), default=list)
    company_sizes: Mapped[list[str]] = mapped_column(ARRAY(String), default=list)  # e.g. "11-50", "51-200"
    countries: Mapped[list[str]] = mapped_column(ARRAY(String), default=list)  # ISO-3166 alpha-2 or names
    revenue_min_usd: Mapped[int | None] = mapped_column(Integer)
    revenue_max_usd: Mapped[int | None] = mapped_column(Integer)
    job_titles: Mapped[list[str]] = mapped_column(ARRAY(String), default=list)
    seniorities: Mapped[list[str]] = mapped_column(ARRAY(String), default=list)
    keywords: Mapped[list[str]] = mapped_column(ARRAY(String), default=list)
    personas: Mapped[list] = mapped_column(JSONB, default=list)  # [{name, title, goals, pains}]
    pain_points: Mapped[list[str]] = mapped_column(ARRAY(String), default=list)
    buying_signals: Mapped[list[str]] = mapped_column(ARRAY(String), default=list)
    generated_by_ai: Mapped[bool] = mapped_column(Boolean, default=False)
    simulated: Mapped[bool] = mapped_column(Boolean, default=False)
    confidence: Mapped[float | None] = mapped_column(Float)
    rationale: Mapped[str] = mapped_column(Text, default="")
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approved_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
