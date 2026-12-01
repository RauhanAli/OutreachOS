"""Lead discovery: run an ICP against a provider, then deduplicate and merge into the workspace with provenance."""

import uuid
from datetime import UTC, datetime
from urllib.parse import urlsplit

import tldextract
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.integrations.leads.base import CompanyRecord, ContactRecord, ProviderError, SearchFilters
from app.integrations.leads.registry import get_provider
from app.models import ICP, Company, Contact, DiscoveryRun, Job
from app.services import usage

_extract = tldextract.TLDExtract(suffix_list_urls=())  # bundled public-suffix snapshot; no network at runtime
EMAIL_RANK = {"verified": 5, "unverified": 4, "demo": 3, "guessed": 2, "invalid": 1, "unavailable": 0}


def normalize_domain(value: str | None) -> str | None:
    if not value:
        return None
    v = value.strip().lower()
    if "://" in v:
        v = urlsplit(v).hostname or ""
    v = v.split("/")[0].split(":")[0].removeprefix("www.")
    if not v or "." not in v:
        return None
    ext = _extract(v)
    if ext.domain and ext.suffix:
        return f"{ext.domain}.{ext.suffix}"
    return v  # e.g. reserved TLDs such as .example


def filters_from_icp(icp: ICP, max_contacts: int) -> SearchFilters:
    return SearchFilters(industries=list(icp.industries or []), company_sizes=list(icp.company_sizes or []),
                         countries=list(icp.countries or []), job_titles=list(icp.job_titles or []),
                         seniorities=list(icp.seniorities or []), keywords=list(icp.keywords or []),
                         max_contacts=max_contacts)


def _prov(provider: str, ref: str | None, fields: list[str]) -> dict:
    return {"provider": provider, "ref": ref, "fetched_at": datetime.now(UTC).isoformat(), "fields": fields}


def upsert_company(db: Session, workspace_id: uuid.UUID, rec: CompanyRecord, is_demo: bool) -> tuple[Company, bool]:
    domain = normalize_domain(rec.domain or rec.website)
    company = None
    if domain:
        company = db.scalar(select(Company).where(Company.workspace_id == workspace_id, Company.domain == domain))
    if not company:
        company = db.scalar(select(Company).where(Company.workspace_id == workspace_id, Company.domain.is_(None),
                                                  func.lower(Company.name) == rec.name.lower()))
    created = company is None
    if created:
        company = Company(workspace_id=workspace_id, name=rec.name, domain=domain, provenance=[], is_demo=is_demo)
        db.add(company)
    # Fill gaps only; never overwrite existing values with a different provider's data silently.
    for attr in ("website", "description", "industry", "employee_count", "country", "city", "annual_revenue_usd", "linkedin_url"):
        val = getattr(rec, attr)
        if val and not getattr(company, attr):
            setattr(company, attr, val)
    if not company.domain and domain:
        company.domain = domain
    company.provenance = [*(company.provenance or []), _prov(rec.provider, rec.ref, rec.fields)][-10:]
    db.flush()
    return company, created


def upsert_contact(db: Session, workspace_id: uuid.UUID, rec: ContactRecord, company: Company | None, is_demo: bool) -> tuple[Contact, bool]:
    email = rec.email.strip().lower() if rec.email else None
    contact = None
    if rec.ref:
        contact = db.scalar(select(Contact).where(Contact.workspace_id == workspace_id, Contact.source_provider == rec.provider,
                                                  Contact.source_ref == rec.ref))
    if not contact and email:
        contact = db.scalar(select(Contact).where(Contact.workspace_id == workspace_id, Contact.email == email))
    if not contact and company:
        contact = db.scalar(select(Contact).where(Contact.workspace_id == workspace_id, Contact.company_id == company.id,
                                                  func.lower(Contact.full_name) == rec.full_name.lower()))
    created = contact is None
    now = datetime.now(UTC)
    if created:
        contact = Contact(workspace_id=workspace_id, full_name=rec.full_name, source_provider=rec.provider,
                          source_ref=rec.ref, source_fetched_at=now, is_demo=is_demo, provenance=[], status="new")
        db.add(contact)
    for attr in ("first_name", "last_name", "title", "seniority", "department", "phone", "linkedin_url", "country", "city"):
        val = getattr(rec, attr)
        if val and not getattr(contact, attr):
            setattr(contact, attr, val)
    if company and not contact.company_id:
        contact.company_id = company.id
    if email and EMAIL_RANK.get(rec.email_status, 0) > EMAIL_RANK.get(contact.email_status, 0):
        clash = db.scalar(select(Contact.id).where(Contact.workspace_id == workspace_id, Contact.email == email,
                                                   Contact.id != contact.id)) if contact.id else None
        if not clash:
            contact.email, contact.email_status = email, rec.email_status
    fields = [a for a in ("full_name", "title", "seniority", "email", "linkedin_url", "country") if getattr(rec, a)]
    contact.provenance = [*(contact.provenance or []), _prov(rec.provider, rec.ref, fields) | {"email_status": rec.email_status}][-10:]
    db.flush()
    return contact, created


def run_discovery(db: Session, job: Job, run_id: uuid.UUID) -> dict:
    run = db.get(DiscoveryRun, run_id)
    icp = db.get(ICP, run.icp_id) if run.icp_id else None
    ws_id = run.workspace_id
    from app.models import Workspace

    org_id = db.get(Workspace, ws_id).organization_id
    max_contacts = int(run.filters.get("max_contacts", 25))
    provider = get_provider(db, ws_id, run.provider)
    if not provider.is_demo:
        usage.check_quota(db, org_id, "leads_discovered", max_contacts)
    filters = filters_from_icp(icp, max_contacts) if icp else SearchFilters(max_contacts=max_contacts)
    for k in ("industries", "company_sizes", "countries", "job_titles", "seniorities", "keywords"):
        if run.filters.get(k):
            setattr(filters, k, run.filters[k])
    run.status = "running"
    db.flush()
    try:
        result = provider.search(filters)
    except ProviderError as exc:
        run.status, run.error, run.finished_at = "failed", str(exc), datetime.now(UTC)
        db.commit()
        raise AppError(str(exc), code="provider_error") from exc

    companies_created = contacts_created = dupes = 0
    company_ids: set[uuid.UUID] = set()
    company_cache: dict[int, Company] = {}
    for rec in result.contacts:
        company = None
        if rec.company:
            key = id(rec.company)
            if key not in company_cache:
                company_cache[key], c_new = upsert_company(db, ws_id, rec.company, provider.is_demo)
                companies_created += int(c_new)
            company = company_cache[key]
            company_ids.add(company.id)
        _, created = upsert_contact(db, ws_id, rec, company, provider.is_demo)
        contacts_created += int(created)
        dupes += int(not created)
    run.companies_found = len(result.companies)
    run.contacts_found = len(result.contacts)
    run.companies_created, run.contacts_created, run.duplicates_skipped = companies_created, contacts_created, dupes
    run.is_demo = provider.is_demo
    run.status, run.finished_at = "succeeded", datetime.now(UTC)
    if not provider.is_demo:
        usage.record_usage(db, org_id, "leads_discovered", contacts_created, ws_id, ref=str(run.id))
    return {"discovery_run_id": str(run.id), "contacts_found": run.contacts_found, "contacts_created": contacts_created,
            "companies_created": companies_created, "duplicates": dupes, "is_demo": provider.is_demo,
            "company_ids": [str(c) for c in company_ids], "notes": result.notes}
