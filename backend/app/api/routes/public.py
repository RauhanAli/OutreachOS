"""Unauthenticated public endpoints: unsubscribe (RFC 8058 one-click compatible) and public plan catalogue."""

import html

from fastapi import APIRouter, Depends
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.db import get_db
from app.models import Workspace
from app.services.compliance import parse_unsubscribe_token, suppress
from app.services.plans import get_plans

router = APIRouter(prefix="/public", tags=["public"])

_PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title><style>body{{font-family:system-ui,sans-serif;max-width:480px;margin:15vh auto;padding:0 20px;color:#111}}
button{{background:#111;color:#fff;border:0;border-radius:8px;padding:10px 18px;font-size:15px;cursor:pointer}}
p{{color:#444;line-height:1.5}}</style></head><body><h1 style="font-size:22px">{title}</h1>{body}</body></html>"""


@router.get("/unsubscribe/{token}", response_class=HTMLResponse)
def unsubscribe_page(token: str, db: Session = Depends(get_db)):
    parsed = parse_unsubscribe_token(token)
    if not parsed:
        return HTMLResponse(_PAGE.format(title="Link not valid", body="<p>This unsubscribe link is invalid.</p>"), status_code=400)
    ws_id, email = parsed
    ws = db.get(Workspace, ws_id)
    sender = html.escape(ws.settings.get("company_legal_name") or ws.name) if ws else "this sender"
    body = (f"<p>Stop receiving emails from {sender} at <b>{html.escape(email)}</b>?</p>"
            f'<form method="post"><button type="submit">Unsubscribe</button></form>')
    return HTMLResponse(_PAGE.format(title="Unsubscribe", body=body))


@router.post("/unsubscribe/{token}", response_class=HTMLResponse)
def unsubscribe(token: str, db: Session = Depends(get_db)):
    """Works for both the confirmation form and mail clients' one-click POST (List-Unsubscribe=One-Click)."""
    parsed = parse_unsubscribe_token(token)
    if not parsed:
        return HTMLResponse(_PAGE.format(title="Link not valid", body="<p>This unsubscribe link is invalid.</p>"), status_code=400)
    ws_id, email = parsed
    if db.get(Workspace, ws_id):
        suppress(db, ws_id, email, "unsubscribe", source="unsubscribe_link")
        db.commit()
    return HTMLResponse(_PAGE.format(title="You're unsubscribed",
                                     body=f"<p>{html.escape(email)} won't receive further emails from this sender.</p>"))


@router.get("/plans")
def plans():
    return [{k: p[k] for k in ("key", "name", "price_monthly_usd", "description", "limits", "features")}
            for p in get_plans().values()] + ([] if settings.stripe_secret_key else [])
