"""Analytics. Every number is either `measured` (counted from recorded events) or `estimate` (derived with
assumptions, labelled). Simulated (dev) activity is excluded from measured metrics and reported separately."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import Date, and_, cast, distinct, func, select
from sqlalchemy.orm import Session

from app.models import AgentRun, Campaign, Contact, EmailEvent, EmailMessage, LeadScore, Opportunity, Reply

POSITIVE = ("interested", "meeting_requested", "need_more_info")


def _m(value, kind="measured", **extra) -> dict:
    return {"value": value, "kind": kind, **extra}


def _rate(n: int, d: int) -> float | None:
    return round(n / d, 4) if d else None


def overview(db: Session, workspace_id: uuid.UUID, days: int = 30) -> dict:
    since = datetime.now(UTC) - timedelta(days=days)
    ws = workspace_id

    def ev(t: str, simulated: bool = False) -> int:
        return db.scalar(select(func.count()).select_from(EmailEvent).where(
            EmailEvent.workspace_id == ws, EmailEvent.type == t, EmailEvent.simulated.is_(simulated),
            EmailEvent.occurred_at >= since)) or 0

    leads = db.scalar(select(func.count()).select_from(Contact).where(Contact.workspace_id == ws, Contact.is_demo.is_(False),
                                                                     Contact.created_at >= since)) or 0
    demo_leads = db.scalar(select(func.count()).select_from(Contact).where(Contact.workspace_id == ws, Contact.is_demo.is_(True),
                                                                          Contact.created_at >= since)) or 0
    qualified = db.scalar(select(func.count(distinct(LeadScore.contact_id))).join(Contact, Contact.id == LeadScore.contact_id)
                          .where(LeadScore.workspace_id == ws, LeadScore.status == "qualified", Contact.is_demo.is_(False),
                                 LeadScore.created_at >= since)) or 0
    sent, delivered, bounced, complained = ev("sent"), ev("delivered"), ev("bounced"), ev("complained")
    sim_sent = ev("sent", True)
    real_reply = and_(Reply.workspace_id == ws, Reply.simulated.is_(False), Reply.received_at >= since,
                      Reply.category.isnot(None), Reply.category.notin_(["out_of_office"]))
    replies = db.scalar(select(func.count()).select_from(Reply).where(real_reply)) or 0
    positive = db.scalar(select(func.count()).select_from(Reply).where(real_reply, Reply.category.in_(POSITIVE))) or 0
    unsubscribes = db.scalar(select(func.count()).select_from(Reply).where(real_reply, Reply.category == "unsubscribe")) or 0
    sim_replies = db.scalar(select(func.count()).select_from(Reply).where(Reply.workspace_id == ws, Reply.simulated.is_(True),
                                                                         Reply.received_at >= since)) or 0
    contacted = db.scalar(select(func.count(distinct(EmailMessage.contact_id))).where(
        EmailMessage.workspace_id == ws, EmailMessage.sent_at >= since, EmailMessage.simulated.is_(False),
        EmailMessage.campaign_id.isnot(None))) or 0
    replied_contacts = db.scalar(select(func.count(distinct(Reply.contact_id))).where(real_reply)) or 0
    opp_q = select(Opportunity).join(Contact, Contact.id == Opportunity.contact_id).where(
        Opportunity.workspace_id == ws, Opportunity.created_at >= since, Contact.is_demo.is_(False))
    opps = db.scalar(select(func.count()).select_from(opp_q.subquery())) or 0
    meetings = db.scalar(select(func.count()).select_from(opp_q.where(
        (Opportunity.meeting_status.in_(["scheduled", "held"])) | (Opportunity.stage == "meeting_scheduled")).subquery())) or 0
    won = db.scalar(select(func.count()).select_from(opp_q.where(Opportunity.stage == "won").subquery())) or 0
    open_q = opp_q.where(Opportunity.stage.notin_(["lost"])).subquery()
    pipeline_value = db.scalar(select(func.coalesce(func.sum(open_q.c.value_cents), 0))) or 0
    ai_cost = db.scalar(select(func.coalesce(func.sum(AgentRun.cost_usd), 0.0)).where(
        AgentRun.workspace_id == ws, AgentRun.simulated.is_(False), AgentRun.started_at >= since)) or 0.0

    return {
        "period_days": days,
        "metrics": {
            "leads_discovered": _m(leads),
            "qualified_leads": _m(qualified),
            "emails_sent": _m(sent),
            "emails_delivered": _m(delivered),
            "bounced": _m(bounced),
            "bounce_rate": _m(_rate(bounced, sent)),
            "complaints": _m(complained),
            "replies": _m(replies),
            "reply_rate": _m(_rate(replied_contacts, contacted), note="contacts who replied / contacts emailed"),
            "positive_replies": _m(positive),
            "positive_reply_rate": _m(_rate(positive, replies), note="share of human replies that were positive"),
            "unsubscribes": _m(unsubscribes),
            "meetings_booked": _m(meetings),
            "opportunities": _m(opps),
            "won": _m(won),
            "pipeline_value_cents": _m(int(pipeline_value), note="sum of values entered on open/won opportunities"),
            "ai_spend_usd": _m(round(float(ai_cost), 4), "measured", note="model token cost recorded per agent run"),
            "cost_per_qualified_lead_usd": _m(round(float(ai_cost) / qualified, 4) if qualified else None, "estimate",
                                              note="AI spend / qualified leads; excludes data-provider and email costs"),
        },
        "simulated_activity": {"emails_sent": sim_sent, "replies": sim_replies, "demo_leads": demo_leads,
                               "note": "Development simulation; excluded from all measured metrics above."},
        "timeseries": timeseries(db, ws, since),
        "campaigns": campaign_table(db, ws, since),
    }


def timeseries(db: Session, ws, since) -> list[dict]:
    day = cast(EmailEvent.occurred_at, Date)
    sends = dict(db.execute(select(day, func.count()).where(EmailEvent.workspace_id == ws, EmailEvent.type == "sent",
                                                            EmailEvent.simulated.is_(False), EmailEvent.occurred_at >= since)
                            .group_by(day)).all())
    rday = cast(Reply.received_at, Date)
    reps = dict(db.execute(select(rday, func.count()).where(Reply.workspace_id == ws, Reply.simulated.is_(False),
                                                            Reply.received_at >= since).group_by(rday)).all())
    out, d = [], since.date()
    while d <= datetime.now(UTC).date():
        out.append({"date": d.isoformat(), "sent": sends.get(d, 0), "replies": reps.get(d, 0)})
        d += timedelta(days=1)
    return out


def campaign_table(db: Session, ws, since) -> list[dict]:
    rows = []
    for c in db.scalars(select(Campaign).where(Campaign.workspace_id == ws, Campaign.status != "archived")).all():
        sent = db.scalar(select(func.count()).select_from(EmailEvent).join(EmailMessage, EmailMessage.id == EmailEvent.message_id)
                         .where(EmailMessage.campaign_id == c.id, EmailEvent.type == "sent", EmailEvent.simulated.is_(False))) or 0
        bounced = db.scalar(select(func.count()).select_from(EmailEvent).join(EmailMessage, EmailMessage.id == EmailEvent.message_id)
                            .where(EmailMessage.campaign_id == c.id, EmailEvent.type == "bounced",
                                   EmailEvent.simulated.is_(False))) or 0
        rq = select(Reply).join(EmailMessage, EmailMessage.id == Reply.in_reply_to_message_id).where(
            EmailMessage.campaign_id == c.id, Reply.simulated.is_(False))
        replies = db.scalar(select(func.count()).select_from(rq.subquery())) or 0
        positive = db.scalar(select(func.count()).select_from(rq.where(Reply.category.in_(POSITIVE)).subquery())) or 0
        sim = db.scalar(select(func.count()).select_from(EmailMessage).where(EmailMessage.campaign_id == c.id,
                                                                            EmailMessage.simulated.is_(True),
                                                                            EmailMessage.sent_at.isnot(None))) or 0
        rows.append({"id": str(c.id), "name": c.name, "status": c.status, "sent": sent, "bounced": bounced,
                     "replies": replies, "positive": positive, "reply_rate": _rate(replies, sent),
                     "bounce_rate": _rate(bounced, sent), "simulated_sent": sim})
    return rows
