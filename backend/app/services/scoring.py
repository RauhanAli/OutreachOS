"""Deterministic, configurable lead scoring.

Each criterion reports its `basis`, so the UI can separate facts from judgement:
- provider_data:  from a licensed data provider (factual, may be stale)
- verified_evidence: quotes mechanically verified against public sources
- ai_assessment:  the research agent's own confidence (an opinion, labelled as such)
"""

import re
import uuid

from sqlalchemy.orm import Session

from app.models import ICP, Company, CompanyResearch, Contact, LeadScore

SCORING_VERSION = "score.v1"
DEFAULT_WEIGHTS = {"industry": 20, "company_size": 15, "geography": 10, "title": 20, "buying_signals": 20,
                   "research_confidence": 10, "contactability": 5}
SIZE_BOUNDS = {"1-10": (1, 10), "11-50": (11, 50), "51-200": (51, 200), "201-500": (201, 500), "501-1000": (501, 1000),
               "1001-5000": (1001, 5000), "5001-10000": (5001, 10000), "10001+": (10001, 10**9)}
COUNTRY_NAMES = {"US": ["united states", "usa", "us"], "GB": ["united kingdom", "uk", "england", "great britain"],
                 "DE": ["germany", "deutschland"], "FR": ["france"], "CA": ["canada"], "AU": ["australia"],
                 "NL": ["netherlands"], "ES": ["spain"], "IT": ["italy"], "IE": ["ireland"], "SE": ["sweden"],
                 "IN": ["india"], "AE": ["united arab emirates", "uae"], "SG": ["singapore"], "PK": ["pakistan"],
                 "SA": ["saudi arabia"], "BR": ["brazil"], "MX": ["mexico"], "JP": ["japan"], "CH": ["switzerland"],
                 "DK": ["denmark"], "NO": ["norway"], "FI": ["finland"], "BE": ["belgium"], "AT": ["austria"],
                 "PL": ["poland"], "PT": ["portugal"], "NZ": ["new zealand"], "ZA": ["south africa"], "IL": ["israel"]}
EMAIL_POINTS = {"verified": 1.0, "unverified": 0.6, "demo": 0.6, "guessed": 0.2}
_STOP = {"and", "of", "the", "&", "for", "head", "senior", "sr", "jr", "lead"}


def _tokens(s: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9]+", s.lower()) if t not in _STOP and len(t) > 1}


def _country_match(value: str | None, targets: list[str]) -> bool:
    if not value:
        return False
    v = value.strip().lower()
    for t in targets:
        t_up = t.strip().upper()
        if v == t.strip().lower() or v in COUNTRY_NAMES.get(t_up, []) or (len(v) == 2 and v.upper() == t_up):
            return True
    return False


def score_contact(contact: Contact, company: Company | None, icp: ICP | None, research: CompanyResearch | None,
                  weights: dict | None = None, threshold: int = 60) -> dict:
    w = {**DEFAULT_WEIGHTS, **(weights or {})}
    breakdown, missing, evidence = [], [], []

    def add(criterion, label, fraction, basis, detail):
        pts = round(w[criterion] * max(0.0, min(1.0, fraction)))
        breakdown.append({"criterion": criterion, "label": label, "points": pts, "max": w[criterion], "basis": basis,
                          "detail": detail})

    # Industry
    if icp and icp.industries and company and company.industry:
        ind = _tokens(company.industry)
        hit = next((i for i in icp.industries if _tokens(i) & ind or i.lower() in company.industry.lower()), None)
        add("industry", "Industry fit", 1.0 if hit else 0.0, "provider_data",
            f"{company.industry} {'matches' if hit else 'is not in'} target industries")
    else:
        add("industry", "Industry fit", 0, "provider_data", "Industry unknown or ICP has no industries")
        if not (company and company.industry):
            missing.append("Company industry")

    # Size
    if icp and icp.company_sizes and company and company.employee_count:
        n = company.employee_count
        hit = any(lo <= n <= hi for s in icp.company_sizes for lo, hi in [SIZE_BOUNDS.get(s, (0, -1))])
        near = any(lo * 0.5 <= n <= hi * 1.5 for s in icp.company_sizes for lo, hi in [SIZE_BOUNDS.get(s, (0, -1))])
        add("company_size", "Company size fit", 1.0 if hit else (0.4 if near else 0.0), "provider_data",
            f"~{n} employees vs target {', '.join(icp.company_sizes)}")
    else:
        add("company_size", "Company size fit", 0, "provider_data", "Employee count unknown or no size target")
        if not (company and company.employee_count):
            missing.append("Employee count")

    # Geography
    country = (company.country if company else None) or contact.country
    if icp and icp.countries:
        ok = _country_match(country, icp.countries)
        add("geography", "Geographic fit", 1.0 if ok else 0.0, "provider_data",
            f"{country or 'Unknown'} vs {', '.join(icp.countries)}")
        if not country:
            missing.append("Location")
    else:
        add("geography", "Geographic fit", 1.0 if country else 0.5, "provider_data", "No geographic restriction in ICP")

    # Title / decision maker
    if icp and icp.job_titles and contact.title:
        ct = _tokens(contact.title)
        best = max((len(_tokens(t) & ct) / max(1, len(_tokens(t))) for t in icp.job_titles), default=0)
        sen_ok = contact.seniority and icp.seniorities and contact.seniority in icp.seniorities
        frac = max(best, 0.5 if sen_ok else 0)
        add("title", "Decision-maker relevance", frac, "provider_data",
            f"'{contact.title}' vs target titles ({round(best * 100)}% term overlap)")
    else:
        add("title", "Decision-maker relevance", 0, "provider_data", "Title unknown or no target titles")
        if not contact.title:
            missing.append("Job title")

    # Signals (verified evidence)
    signals = (research.signals if research else []) or []
    add("buying_signals", "Buying signals", len(signals) / 3, "verified_evidence",
        f"{len(signals)} verified signal(s)" if research else "Not researched yet")
    evidence += [{"signal_id": s["id"], "quote": s["quote"], "source_url": s["source_url"], "type": s["type"]} for s in signals[:5]]
    if not research:
        missing.append("Company research")

    # Research confidence (AI assessment)
    conf = (research.confidence or 0) if research else 0
    add("research_confidence", "Research confidence", conf, "ai_assessment",
        f"Agent confidence {conf:.2f}" + (" (simulated)" if research and research.simulated else ""))

    # Contactability
    add("contactability", "Contactability", EMAIL_POINTS.get(contact.email_status, 0), "provider_data",
        f"Email {contact.email_status}")
    if contact.email_status in ("unavailable", "invalid"):
        missing.append("Deliverable email address")

    total_max = sum(b["max"] for b in breakdown) or 1
    score = round(100 * sum(b["points"] for b in breakdown) / total_max)
    status = "qualified" if score >= threshold else ("nurture" if score >= threshold - 25 else "disqualified")
    top = sorted(breakdown, key=lambda b: b["points"] / max(1, b["max"]), reverse=True)
    reasoning = (f"Score {score}/100 ({status}). Strongest: " + ", ".join(b["label"] for b in top[:2] if b["points"])
                 + ". Weakest: " + ", ".join(b["label"] for b in top[-2:] if b["points"] < b["max"]) + ".")
    hypotheses = (research.need_hypotheses if research else []) or []
    if hypotheses:
        reasoning += " AI assessment of need: " + "; ".join(h["hypothesis"] for h in hypotheses[:2])
    return {"score": score, "status": status, "breakdown": breakdown, "reasoning": reasoning, "evidence": evidence,
            "missing_information": missing}


def score_and_store(db: Session, workspace, contact: Contact, icp: ICP | None, research: CompanyResearch | None) -> LeadScore:
    settings = workspace.settings or {}
    result = score_contact(contact, contact.company, icp, research, settings.get("scoring_weights"),
                           int(settings.get("qualification_threshold", 60)))
    ls = LeadScore(workspace_id=workspace.id, contact_id=contact.id, icp_id=icp.id if icp else None,
                   research_id=research.id if research else None, scoring_version=SCORING_VERSION, **result)
    db.add(ls)
    contact.latest_score = result["score"]
    if contact.status in ("new", "researched", "qualified", "nurture", "disqualified"):
        contact.status = result["status"]
    db.flush()
    return ls


def pick_icp(db: Session, workspace_id: uuid.UUID, icp_id: uuid.UUID | None) -> ICP | None:
    from sqlalchemy import select

    if icp_id:
        return db.scalar(select(ICP).where(ICP.id == icp_id, ICP.workspace_id == workspace_id))
    return db.scalar(select(ICP).where(ICP.workspace_id == workspace_id, ICP.status == "approved")
                     .order_by(ICP.created_at).limit(1))
