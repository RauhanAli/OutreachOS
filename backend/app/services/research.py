"""Company research: gather sources → research agent → mechanical evidence verification → store."""

import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents.definitions import RESEARCH_AGENT, ResearchInput, ResearchSource
from app.agents.guards import quote_in_source
from app.agents.llm import run_agent
from app.integrations.fetcher import FetchError, crawl_site, normalize_url
from app.integrations.leads.registry import integration_secrets
from app.integrations.search.providers import search_web
from app.models import Company, CompanyResearch, Workspace
from app.services import usage
from app.services.business import get_profile, seller_summary

RESEARCH_KEYWORDS = ("about", "news", "press", "blog", "career", "job", "customer", "product", "solution", "partner")


def latest_research(db: Session, workspace_id: uuid.UUID, company_id: uuid.UUID) -> CompanyResearch | None:
    return db.scalar(select(CompanyResearch).where(CompanyResearch.workspace_id == workspace_id,
                                                   CompanyResearch.company_id == company_id,
                                                   CompanyResearch.status == "succeeded")
                     .order_by(CompanyResearch.created_at.desc()).limit(1))


def gather_sources(db: Session, company: Company) -> tuple[list[ResearchSource], list[str]]:
    sources: list[ResearchSource] = []
    errors: list[str] = []
    if company.is_demo:
        # Demo companies live on the reserved .example TLD and cannot be fetched. Use their own (fictional) record
        # as the only source, clearly labelled.
        text = (f"{company.name} is a fictional {company.industry or 'business'} company used for demos. "
                f"It is based in {company.country or 'an unspecified country'} and has about "
                f"{company.employee_count or 'an unknown number of'} employees. {company.description or ''}")
        return [ResearchSource(url=company.website or f"https://{company.domain}", title=f"{company.name} (demo record)",
                               text=text, kind="demo")], []
    if company.website or company.domain:
        try:
            pages, errs = crawl_site(normalize_url(company.website or company.domain), RESEARCH_KEYWORDS, max_pages=5)
            errors += errs
            sources += [ResearchSource(url=p.final_url, title=p.title, text=f"{p.description}\n{p.text}", kind="website")
                        for p in pages]
        except FetchError as exc:
            errors.append(f"website: {exc}")
    keys = {k: (integration_secrets(db, company.workspace_id, k) or {}).get("api_key") for k in ("brave", "tavily")}
    hits = search_web(f'"{company.name}" {company.domain or ""} news OR hiring OR launch', count=5, keys=keys)
    for h in hits:
        if h.url and h.snippet:
            sources.append(ResearchSource(url=h.url, title=h.title, text=h.snippet, kind="search"))
    return sources, errors


def verify_signals(out, sources: list[ResearchSource]) -> tuple[list[dict], int, dict[int, str]]:
    """Keep only signals whose quote literally appears in the cited source. Returns (signals, discarded, index→id)."""
    by_url = {}
    for s in sources:
        by_url.setdefault(s.url.rstrip("/"), "")
        by_url[s.url.rstrip("/")] += "\n" + s.text
    verified, discarded, index_map = [], 0, {}
    for i, sig in enumerate(out.signals):
        text = by_url.get(sig.source_url.rstrip("/"))
        if text is None or not quote_in_source(sig.quote, text):
            discarded += 1
            continue
        sid = f"s{len(verified) + 1}"
        index_map[i] = sid
        verified.append({"id": sid, "type": sig.type, "description": sig.description, "quote": sig.quote,
                         "source_url": sig.source_url, "verified": True})
    return verified, discarded, index_map


def research_company(db: Session, workspace_id: uuid.UUID, company_id: uuid.UUID, *, charge: bool = True) -> CompanyResearch:
    company = db.scalar(select(Company).where(Company.id == company_id, Company.workspace_id == workspace_id))
    ws = db.get(Workspace, workspace_id)
    if charge and not company.is_demo:
        usage.check_quota(db, ws.organization_id, "research_runs", 1)
    research = CompanyResearch(workspace_id=workspace_id, company_id=company.id, status="running")
    db.add(research)
    db.flush()

    sources, errors = gather_sources(db, company)
    research.sources = [{"url": s.url, "title": s.title, "kind": s.kind, "fetched_at": datetime.now(UTC).isoformat()}
                        for s in sources] + [{"error": e} for e in errors]
    if not sources:
        research.status = "insufficient_data"
        research.error = "No public sources could be fetched for this company. " + "; ".join(errors)[:500]
        research.confidence = 0.0
        return research

    facts = {k: getattr(company, k) for k in ("industry", "employee_count", "country", "city", "description")}
    result = run_agent(db, workspace_id, RESEARCH_AGENT,
                       ResearchInput(seller_summary=str(seller_summary(get_profile(db, workspace_id), ws)),
                                     company_name=company.name, company_domain=company.domain, company_facts=facts,
                                     sources=sources),
                       subject_type="company", subject_id=company.id, input_summary={"sources": len(sources)})
    out = result.output
    signals, discarded, index_map = verify_signals(out, sources)
    research.what_they_do, research.summary = out.what_they_do, out.summary
    research.signals = signals
    research.discarded_signals = discarded
    research.need_hypotheses = [
        {"hypothesis": h.hypothesis, "signal_ids": [index_map[i] for i in h.signal_indices if i in index_map]}
        for h in out.need_hypotheses
    ]
    # A hypothesis whose supporting evidence was all discarded is dropped.
    research.need_hypotheses = [h for h in research.need_hypotheses if h["signal_ids"]]
    total = len(out.signals) or 1
    research.confidence = round(out.confidence * (1 - 0.5 * discarded / total), 3)
    research.simulated = result.simulated
    research.agent_run_id = result.run.id
    research.status = "succeeded"
    if charge and not company.is_demo:
        usage.record_usage(db, ws.organization_id, "research_runs", 1, workspace_id, ref=str(research.id))
    return research
