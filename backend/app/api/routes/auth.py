from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy.orm import Session

from app.api.deps import ACCESS_COOKIE, REFRESH_COOKIE, client_ip, get_current_user
from app.core.config import settings
from app.core.db import get_db
from app.core.errors import unauthorized
from app.core.ratelimit import check_rate_limit
from app.models import User
from app.services import accounts

router = APIRouter(prefix="/auth", tags=["auth"])


class RegisterIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=10, max_length=200)
    full_name: str = Field(min_length=1, max_length=200)
    company_name: str = Field(default="", max_length=200)


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(max_length=200)


class UserOut(BaseModel):
    id: str
    email: str
    full_name: str


class SessionOut(BaseModel):
    user: UserOut
    workspaces: list[dict]
    access_token: str | None = None  # also set as httpOnly cookie; returned for API clients


def _set_cookies(response: Response, access: str, refresh: str) -> None:
    common = {"httponly": True, "secure": settings.cookie_secure, "samesite": "lax", "domain": settings.cookie_domain}
    response.set_cookie(ACCESS_COOKIE, access, max_age=settings.access_token_ttl_minutes * 60, path="/", **common)
    response.set_cookie(REFRESH_COOKIE, refresh, max_age=settings.refresh_token_ttl_days * 86400,
                        path="/api/v1/auth", **common)
    # Non-sensitive marker so the web app's edge proxy can route signed-in users without seeing any token.
    response.set_cookie("oos_session", "1", max_age=settings.refresh_token_ttl_days * 86400, path="/",
                        secure=settings.cookie_secure, samesite="lax", domain=settings.cookie_domain)


def _clear_cookies(response: Response) -> None:
    response.delete_cookie(ACCESS_COOKIE, path="/", domain=settings.cookie_domain)
    response.delete_cookie(REFRESH_COOKIE, path="/api/v1/auth", domain=settings.cookie_domain)
    response.delete_cookie("oos_session", path="/", domain=settings.cookie_domain)


def _session_out(db: Session, user: User, access: str | None = None) -> SessionOut:
    return SessionOut(
        user=UserOut(id=str(user.id), email=user.email, full_name=user.full_name),
        workspaces=[{**w, "id": str(w["id"]), "organization_id": str(w["organization_id"])}
                    for w in accounts.list_user_workspaces(db, user)],
        access_token=access,
    )


@router.post("/register", response_model=SessionOut, status_code=201)
def register(body: RegisterIn, request: Request, response: Response, db: Session = Depends(get_db)):
    check_rate_limit(f"register:{client_ip(request)}", limit=10, window_seconds=3600)
    user, _ = accounts.register(db, email=body.email, password=body.password, full_name=body.full_name,
                                company_name=body.company_name)
    access, refresh = accounts.issue_session(db, user, request.headers.get("user-agent"))
    db.commit()
    _set_cookies(response, access, refresh)
    return _session_out(db, user, access)


@router.post("/login", response_model=SessionOut)
def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    check_rate_limit(f"login:ip:{client_ip(request)}", limit=30, window_seconds=600)
    check_rate_limit(f"login:email:{body.email.lower()}", limit=10, window_seconds=600)
    user = accounts.authenticate(db, body.email, body.password)
    if not user:
        raise unauthorized("Incorrect email or password")
    access, refresh = accounts.issue_session(db, user, request.headers.get("user-agent"))
    db.commit()
    _set_cookies(response, access, refresh)
    return _session_out(db, user, access)


@router.post("/refresh", response_model=SessionOut)
def refresh(request: Request, response: Response, db: Session = Depends(get_db)):
    token = request.cookies.get(REFRESH_COOKIE)
    if not token:
        raise unauthorized()
    result = accounts.rotate_refresh(db, token, request.headers.get("user-agent"))
    db.commit()
    if not result:
        _clear_cookies(response)
        raise unauthorized("Session expired")
    user, access, new_refresh = result
    _set_cookies(response, access, new_refresh)
    return _session_out(db, user, access)


@router.post("/logout", status_code=204)
def logout(request: Request, response: Response, db: Session = Depends(get_db)):
    accounts.revoke_refresh(db, request.cookies.get(REFRESH_COOKIE))
    db.commit()
    _clear_cookies(response)


@router.get("/me", response_model=SessionOut)
def me(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return _session_out(db, user)


class ProfileIn(BaseModel):
    full_name: str = Field(min_length=1, max_length=200)


@router.patch("/me", response_model=SessionOut)
def update_profile(body: ProfileIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    user.full_name = body.full_name.strip()
    db.commit()
    return _session_out(db, user)


class ForgotIn(BaseModel):
    email: EmailStr


@router.post("/forgot-password")
def forgot_password(body: ForgotIn, request: Request, db: Session = Depends(get_db)):
    check_rate_limit(f"forgot:{client_ip(request)}", limit=5, window_seconds=900)
    link = accounts.request_password_reset(db, body.email)
    db.commit()
    out = {"message": "If an account exists for that email, a reset link has been sent."}
    if link and settings.email_transport == "dev_sink":
        out["dev_reset_link"] = link  # development only: no real email is sent by the dev sink
    return out


class ResetIn(BaseModel):
    token: str = Field(max_length=200)
    password: str = Field(min_length=10, max_length=200)


@router.post("/reset-password")
def reset_password(body: ResetIn, request: Request, db: Session = Depends(get_db)):
    check_rate_limit(f"reset:{client_ip(request)}", limit=10, window_seconds=900)
    accounts.reset_password(db, body.token, body.password)
    db.commit()
    return {"message": "Password updated. Please sign in."}


class ChangePasswordIn(BaseModel):
    current_password: str = Field(max_length=200)
    new_password: str = Field(min_length=10, max_length=200)


@router.post("/change-password")
def change_password(body: ChangePasswordIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    accounts.change_password(db, user, body.current_password, body.new_password)
    db.commit()
    return {"message": "Password changed."}


class AcceptInviteIn(BaseModel):
    token: str = Field(max_length=200)


@router.post("/accept-invite", response_model=SessionOut)
def accept_invite(body: AcceptInviteIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    accounts.accept_invitation(db, body.token, user)
    db.commit()
    return _session_out(db, user)
