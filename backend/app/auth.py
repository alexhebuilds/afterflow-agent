import hashlib
import hmac
import secrets
from datetime import timedelta
from typing import Annotated, TypeAlias

from fastapi import Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import Login, User, get_db, now, uid

DB: TypeAlias = Annotated[Session, Depends(get_db)]  # noqa: UP040
COOKIE = "traceweave_session"


def digest(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    hashed = hashlib.scrypt(password.encode(), salt=salt.encode(), n=16384, r=8, p=1)
    return f"{salt}:{hashed.hex()}"


def check_password(password: str, stored: str) -> bool:
    salt, expected = stored.split(":")
    actual = hashlib.scrypt(password.encode(), salt=salt.encode(), n=16384, r=8, p=1)
    return hmac.compare_digest(actual.hex(), expected)


def find_login(request: Request, db: Session) -> Login | None:
    raw = request.cookies.get(COOKIE, "")
    login = db.get(Login, digest(raw)) if raw else None
    return login if login and login.expires > now() else None


def issue_login(
    response: Response,
    db: Session,
    user: User | None = None,
    claim_owner: str | None = None,
) -> Login:
    raw = secrets.token_urlsafe(32)
    settings = get_settings()
    login = Login(
        token=digest(raw),
        owner=user.id if user else uid(),
        user_id=user.id if user else None,
        claim_owner=claim_owner,
        csrf=secrets.token_urlsafe(32),
        expires=now() + timedelta(days=settings.session_days),
    )
    db.add(login)
    db.flush()
    response.set_cookie(
        COOKIE,
        raw,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        max_age=settings.session_days * 86400,
        path="/",
    )
    return login


def identity(login: Login, db: Session) -> dict:
    user = db.get(User, login.user_id) if login.user_id else None
    return {
        "role": user.role if user else "visitor",
        "name": user.name if user else "访客",
        "email": user.email if user else None,
        "user_id": user.id if user else None,
        "csrf": login.csrf,
        "claim_available": bool(login.claim_owner),
    }


def require_login(request: Request, db: DB) -> Login:
    login = find_login(request, db)
    if not login:
        raise HTTPException(401, "登录已过期，请刷新页面后重试")
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        token = request.headers.get("x-csrf-token", "")
        if not hmac.compare_digest(token, login.csrf):
            raise HTTPException(403, "请求校验失败，请刷新页面")
    return login


Auth: TypeAlias = Annotated[Login, Depends(require_login)]  # noqa: UP040


def is_seller(login: Login, db: Session) -> bool:
    user = db.get(User, login.user_id) if login.user_id else None
    return bool(user and user.role == "seller")


def require_buyer(login: Login, db: Session) -> User:
    if not login.user_id:
        raise HTTPException(401, "请先登录或注册买家账号")
    user = db.get(User, login.user_id)
    if not user or user.role != "buyer":
        raise HTTPException(403, "此功能仅限买家账号")
    return user


def seller(login: Login, db: Session) -> None:
    if not is_seller(login, db):
        raise HTTPException(403, "需要工作人员账号")
