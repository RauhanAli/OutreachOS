"""LangGraph orchestration of the multi-step agent flows.

The DB session is passed through `config["configurable"]["db"]` (not graph state) so state stays small and
serialisable. Human approval checkpoints are modelled as persisted DB states (e.g. messages in
`pending_approval`) at which a graph ends; approval is a separate, audited user action, so checkpoints survive
worker restarts without a graph checkpointer.
"""

import uuid
from typing import TypedDict

import httpx
from langgraph.graph import END, START, StateGraph
from langgraph.types import RetryPolicy
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models import BusinessProfile, Contact, Reply, Workspace
from app.models.enums import ProfileStatus

NETWORK_RETRY = RetryPolicy(max_attempts=3, initial_interval=1.0, retry_on=(httpx.TransportError,))


def _db(config) -> Session:
    return config["configurable"]["db"]


# ================================ Business intelligence graph =================================

class BusinessState(TypedDict, total=False):
    profile_id: str
    pages: list
    sources: list
    fetch_errors: list[str]
    simulated: bool
    error: str


def _bi_fetch(state: BusinessState, config) -> BusinessState:
    from app.integrations.fetcher import FetchError
    from app.services.business import fetch_business_pages

    profile = _db(config).get(BusinessProfile, uuid.UUID(state["profile_id"]))
    try:
        pages, sources, errors = fetch_business_pages(profile.website_url)
    except FetchError as exc:
        if not (profile.user_description or profile.user_products):
            raise AppError(f"Could not read {profile.website_url}: {exc}. Add a description and try again.",
                           code="website_unreachable") from exc
        pages, sources, errors = [], [], [str(exc)]
    return {"pages": pages, "sources": sources, "fetch_errors": errors}


def _bi_extract(state: BusinessState, config) -> BusinessState:
    from app.agents.definitions import BUSINESS_AGENT
    from app.agents.llm import run_agent
    from app.services.business import apply_business_output, build_business_input

    db = _db(config)
    profile = db.get(BusinessProfile, uuid.UUID(state["profile_id"]))
    result = run_agent(db, profile.workspace_id, BUSINESS_AGENT, build_business_input(profile, state["pages"]),
                       subject_type="business_profile", subject_id=profile.id,
                       input_summary={"pages": len(state["pages"]), "fetch_errors": state.get("fetch_errors", [])})
    apply_business_output(db, profile, result.output, state["sources"], result.simulated, result.run.id)
    return {"simulated": result.simulated}


def build_business_graph():
    g = StateGraph(BusinessState)
    g.add_node("fetch_site", _bi_fetch, retry_policy=NETWORK_RETRY)
    g.add_node("extract_profile", _bi_extract)
    g.add_edge(START, "fetch_site")
    g.add_edge("fetch_site", "extract_profile")
    g.add_edge("extract_profile", END)
    return g.compile()


def run_business_graph(db: Session, profile: BusinessProfile) -> dict:
    try:
        state = build_business_graph().invoke({"profile_id": str(profile.id)}, config={"configurable": {"db": db}})
    except AppError as exc:
        profile.status, profile.error = ProfileStatus.failed.value, exc.message
        db.commit()
        raise
    return {"simulated": state.get("simulated", False), "fetch_errors": state.get("fetch_errors", [])}


# ================================ Prospect graph (research → qualify) =========================

class ProspectState(TypedDict, total=False):
    contact_id: str
    icp_id: str | None
    force_research: bool
    research_id: str | None
    score: int
    status: str


def _p_research(state: ProspectState, config) -> ProspectState:
    from app.services.research import latest_research, research_company

    db = _db(config)
    contact = db.get(Contact, uuid.UUID(state["contact_id"]))
    if not contact.company_id:
        return {"research_id": None}
    existing = None if state.get("force_research") else latest_research(db, contact.workspace_id, contact.company_id)
    research = existing or research_company(db, contact.workspace_id, contact.company_id)
    return {"research_id": str(research.id) if research.status == "succeeded" else None}


def _p_qualify(state: ProspectState, config) -> ProspectState:
    from app.models import CompanyResearch
    from app.services.scoring import pick_icp, score_and_store

    db = _db(config)
    contact = db.get(Contact, uuid.UUID(state["contact_id"]))
    ws = db.get(Workspace, contact.workspace_id)
    icp = pick_icp(db, ws.id, uuid.UUID(state["icp_id"]) if state.get("icp_id") else None)
    research = db.get(CompanyResearch, uuid.UUID(state["research_id"])) if state.get("research_id") else None
    if research and contact.status == "new":
        contact.status = "researched"
    ls = score_and_store(db, ws, contact, icp, research)
    return {"score": ls.score, "status": ls.status}


def build_prospect_graph():
    g = StateGraph(ProspectState)
    g.add_node("research_company", _p_research, retry_policy=NETWORK_RETRY)
    g.add_node("qualify_lead", _p_qualify)
    g.add_edge(START, "research_company")
    g.add_edge("research_company", "qualify_lead")
    g.add_edge("qualify_lead", END)
    return g.compile()


_PROSPECT_GRAPH = None


def run_prospect_graph(db: Session, contact_id: uuid.UUID, icp_id: uuid.UUID | None, force_research: bool = False) -> dict:
    global _PROSPECT_GRAPH
    _PROSPECT_GRAPH = _PROSPECT_GRAPH or build_prospect_graph()
    return _PROSPECT_GRAPH.invoke({"contact_id": str(contact_id), "icp_id": str(icp_id) if icp_id else None,
                                   "force_research": force_research}, config={"configurable": {"db": db}})


# ================================ Reply graph =================================================

class ReplyState(TypedDict, total=False):
    reply_id: str
    handled_by_rule: bool


def _r_guards(state: ReplyState, config) -> ReplyState:
    from app.services.inbox import apply_rule_guards

    db = _db(config)
    return {"handled_by_rule": apply_rule_guards(db, db.get(Reply, uuid.UUID(state["reply_id"])))}


def _r_stop(state: ReplyState, config) -> ReplyState:
    from app.services.inbox import stop_sequence_on_reply

    db = _db(config)
    stop_sequence_on_reply(db, db.get(Reply, uuid.UUID(state["reply_id"])))
    return {}


def _r_classify(state: ReplyState, config) -> ReplyState:
    from app.services.inbox import classify

    db = _db(config)
    classify(db, db.get(Reply, uuid.UUID(state["reply_id"])))
    return {}


def _r_crm(state: ReplyState, config) -> ReplyState:
    from app.services.inbox import apply_crm_effects

    db = _db(config)
    apply_crm_effects(db, db.get(Reply, uuid.UUID(state["reply_id"])))
    return {}


def _r_policy(state: ReplyState, config) -> ReplyState:
    from app.services.inbox import apply_response_policy

    db = _db(config)
    apply_response_policy(db, db.get(Reply, uuid.UUID(state["reply_id"])))
    return {}


def build_reply_graph():
    g = StateGraph(ReplyState)
    g.add_node("deterministic_guards", _r_guards)
    g.add_node("stop_sequence", _r_stop)
    g.add_node("classify_reply", _r_classify)
    g.add_node("crm_effects", _r_crm)
    g.add_node("response_policy", _r_policy)
    g.add_edge(START, "deterministic_guards")
    # Unsubscribe/auto-replies are fully handled by rules; everything else is a human reply.
    g.add_conditional_edges("deterministic_guards", lambda s: END if s.get("handled_by_rule") else "stop_sequence")
    g.add_edge("stop_sequence", "classify_reply")
    g.add_edge("classify_reply", "crm_effects")
    g.add_edge("crm_effects", "response_policy")
    g.add_edge("response_policy", END)
    return g.compile()


_REPLY_GRAPH = None


def run_reply_graph(db: Session, reply: Reply) -> Reply:
    global _REPLY_GRAPH
    _REPLY_GRAPH = _REPLY_GRAPH or build_reply_graph()
    _REPLY_GRAPH.invoke({"reply_id": str(reply.id)}, config={"configurable": {"db": db}})
    return reply
