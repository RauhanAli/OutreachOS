import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base, IdMixin, TimestampMixin
from app.models.base import WorkspaceScoped


class Company(IdMixin, TimestampMixin, WorkspaceScoped, Base):
    __tablename__ = "companies"
    __table_args__ = (
        UniqueConstraint("workspace_id", "domain"),
        Index("ix_companies_ws_name", "workspace_id", "name"),
    )
    name: Mapped[str] = mapped_column(String(300))
    domain: Mapped[str | None] = mapped_column(String(255))  # normalised registrable domain, dedup key
    website: Mapped[str | None] = mapped_column(String(500))
    description: Mapped[str | None] = mapped_column(Text)
    industry: Mapped[str | None] = mapped_column(String(200))
    employee_count: Mapped[int | None] = mapped_column(Integer)
    country: Mapped[str | None] = mapped_column(String(100))
    city: Mapped[str | None] = mapped_column(String(150))
    annual_revenue_usd: Mapped[int | None] = mapped_column(Integer)
    linkedin_url: Mapped[str | None] = mapped_column(String(500))
    # Provenance: [{provider, ref, fetched_at, fields:[...]}] — every provider that contributed data
    provenance: Mapped[list] = mapped_column(JSONB, default=list)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)

    contacts: Mapped[list["Contact"]] = relationship(back_populates="company")


class Contact(IdMixin, TimestampMixin, WorkspaceScoped, Base):
    __tablename__ = "contacts"
    __table_args__ = (
        Index("uq_contacts_ws_email", "workspace_id", "email", unique=True, postgresql_where=text("email IS NOT NULL")),
        Index(
            "uq_contacts_ws_provider_ref",
            "workspace_id", "source_provider", "source_ref",
            unique=True, postgresql_where=text("source_ref IS NOT NULL"),
        ),
        Index("ix_contacts_ws_status", "workspace_id", "status"),
    )
    company_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("companies.id", ondelete="SET NULL"), index=True
    )
    first_name: Mapped[str | None] = mapped_column(String(120))
    last_name: Mapped[str | None] = mapped_column(String(120))
    full_name: Mapped[str] = mapped_column(String(250))
    title: Mapped[str | None] = mapped_column(String(250))
    seniority: Mapped[str | None] = mapped_column(String(60))
    department: Mapped[str | None] = mapped_column(String(120))
    email: Mapped[str | None] = mapped_column(String(320))  # lower-cased
    email_status: Mapped[str] = mapped_column(String(20), default="unavailable")
    phone: Mapped[str | None] = mapped_column(String(60))
    linkedin_url: Mapped[str | None] = mapped_column(String(500))
    country: Mapped[str | None] = mapped_column(String(100))
    city: Mapped[str | None] = mapped_column(String(150))
    status: Mapped[str] = mapped_column(String(20), default="new")
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    source_provider: Mapped[str | None] = mapped_column(String(50))
    source_ref: Mapped[str | None] = mapped_column(String(200))
    source_fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    provenance: Mapped[list] = mapped_column(JSONB, default=list)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    latest_score: Mapped[int | None] = mapped_column(Integer)  # denormalised from lead_scores for list views

    company: Mapped[Company | None] = relationship(back_populates="contacts")


class DiscoveryRun(IdMixin, TimestampMixin, WorkspaceScoped, Base):
    __tablename__ = "discovery_runs"
    icp_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("icps.id", ondelete="SET NULL"))
    provider: Mapped[str] = mapped_column(String(50))
    filters: Mapped[dict] = mapped_column(JSONB, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="queued")
    companies_found: Mapped[int] = mapped_column(Integer, default=0)
    contacts_found: Mapped[int] = mapped_column(Integer, default=0)
    companies_created: Mapped[int] = mapped_column(Integer, default=0)
    contacts_created: Mapped[int] = mapped_column(Integer, default=0)
    duplicates_skipped: Mapped[int] = mapped_column(Integer, default=0)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    error: Mapped[str | None] = mapped_column(Text)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))


class CompanyResearch(IdMixin, TimestampMixin, WorkspaceScoped, Base):
    __tablename__ = "company_research"
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("companies.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="queued")
    summary: Mapped[str] = mapped_column(Text, default="")
    what_they_do: Mapped[str] = mapped_column(Text, default="")
    # [{id, type, description, quote, source_url, verified}] — verified = quote found in fetched source text
    signals: Mapped[list] = mapped_column(JSONB, default=list)
    need_hypotheses: Mapped[list] = mapped_column(JSONB, default=list)  # AI assessment: [{hypothesis, signal_ids}]
    sources: Mapped[list] = mapped_column(JSONB, default=list)  # [{url, title, fetched_at, kind}]
    confidence: Mapped[float | None] = mapped_column(Float)
    discarded_signals: Mapped[int] = mapped_column(Integer, default=0)
    simulated: Mapped[bool] = mapped_column(Boolean, default=False)
    error: Mapped[str | None] = mapped_column(Text)
    agent_run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))


class LeadScore(IdMixin, TimestampMixin, WorkspaceScoped, Base):
    __tablename__ = "lead_scores"
    contact_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("contacts.id", ondelete="CASCADE"), index=True)
    icp_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("icps.id", ondelete="SET NULL"))
    research_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("company_research.id", ondelete="SET NULL")
    )
    score: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20))  # qualified | nurture | disqualified
    breakdown: Mapped[list] = mapped_column(JSONB, default=list)  # [{criterion, points, max, basis, detail}]
    reasoning: Mapped[str] = mapped_column(Text, default="")
    evidence: Mapped[list] = mapped_column(JSONB, default=list)
    missing_information: Mapped[list] = mapped_column(JSONB, default=list)
    scoring_version: Mapped[str] = mapped_column(String(20))
