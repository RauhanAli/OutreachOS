"""Provider-independent lead discovery interface.

Adapters translate our ICP filters into a licensed provider's API and return normalised records. Adapters
must never fabricate data: fields the provider doesn't return stay None, and email status is mapped from
what the provider reports (a provider "guess" is stored as `guessed`, never as `verified`).
"""

from dataclasses import dataclass, field


@dataclass
class SearchFilters:
    industries: list[str] = field(default_factory=list)
    company_sizes: list[str] = field(default_factory=list)
    countries: list[str] = field(default_factory=list)
    job_titles: list[str] = field(default_factory=list)
    seniorities: list[str] = field(default_factory=list)
    keywords: list[str] = field(default_factory=list)
    max_contacts: int = 25


@dataclass
class CompanyRecord:
    provider: str
    ref: str | None
    name: str
    domain: str | None = None
    website: str | None = None
    description: str | None = None
    industry: str | None = None
    employee_count: int | None = None
    country: str | None = None
    city: str | None = None
    annual_revenue_usd: int | None = None
    linkedin_url: str | None = None
    fields: list[str] = field(default_factory=list)  # which fields the provider actually supplied


@dataclass
class ContactRecord:
    provider: str
    ref: str | None
    full_name: str
    company: CompanyRecord | None = None
    first_name: str | None = None
    last_name: str | None = None
    title: str | None = None
    seniority: str | None = None
    department: str | None = None
    email: str | None = None
    email_status: str = "unavailable"
    phone: str | None = None
    linkedin_url: str | None = None
    country: str | None = None
    city: str | None = None


@dataclass
class DiscoveryResult:
    contacts: list[ContactRecord]
    companies: list[CompanyRecord]
    credits_used: int = 0
    notes: list[str] = field(default_factory=list)


class ProviderError(Exception):
    pass


class LeadProvider:
    name = "base"
    is_demo = False
    label = ""
    required_credentials: tuple[str, ...] = ()

    def search(self, filters: SearchFilters) -> DiscoveryResult:  # pragma: no cover
        raise NotImplementedError

    def verify(self) -> None:
        """Raise ProviderError if credentials are invalid."""
