import hashlib
import re
import secrets
import time
import uuid
from collections import Counter, deque
from datetime import datetime, timedelta
from threading import BoundedSemaphore, Lock
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy import ForeignKey, String, DateTime, delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, Session, mapped_column

from .config import get_settings
from .db import Base, get_db
from .identity import entra_principal


Role = Literal["admin", "operator", "viewer"]
_COOKIE = "dejaops_session"
_DUMMY_SALT = secrets.token_bytes(16)
_LOGIN_LOCK = Lock()
_LOGIN_SLOTS = BoundedSemaphore(3)
_LOGIN_ATTEMPTS: deque[tuple[float, str]] = deque()
_ATTEMPTS_BY_IP: Counter[str] = Counter()


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    email: Mapped[str] = mapped_column(String(254), unique=True)
    password_hash: Mapped[str] = mapped_column(String(160))
    role: Mapped[str] = mapped_column(String(16))
    active: Mapped[bool] = mapped_column(default=True)


class LoginSession(Base):
    __tablename__ = "login_sessions"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(), index=True)


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: SecretStr = Field(min_length=1, max_length=256)


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    email: str
    role: Role


def _scrypt(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**15, r=8, p=3, maxmem=64 * 1024**2, dklen=32)


def create_user(db: Session, email: str, password: str, role: Role) -> User:
    normalized_email = email.strip().casefold()
    if len(normalized_email) > 254 or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", normalized_email):
        raise ValueError("Enter a valid email address")
    if not 12 <= len(password) <= 256:
        raise ValueError("Password must be between 12 and 256 characters")
    if role not in ("admin", "operator", "viewer"):
        raise ValueError("Invalid role")
    salt = secrets.token_bytes(16)
    user = User(email=normalized_email, password_hash=f"scrypt1:{salt.hex()}:{_scrypt(password, salt).hex()}", role=role)
    db.add(user)
    db.flush()
    return user


def _validate_password(user: User | None, password: str) -> bool:
    if user is None:
        _scrypt(password, _DUMMY_SALT)
        return False
    version, salt, expected = user.password_hash.split(":")
    return version == "scrypt1" and secrets.compare_digest(_scrypt(password, bytes.fromhex(salt)), bytes.fromhex(expected))


def _now() -> datetime:
    return datetime.utcnow()


def _session_hash(request: Request) -> str | None:
    token = request.cookies.get(_COOKIE)
    if not token or not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
        return None
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def require_browser_origin(request: Request) -> None:
    if request.headers.get("origin") not in get_settings().browser_origins:
        raise HTTPException(403, "Request origin is not allowed")


def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    settings = get_settings()
    if settings.auth_provider == "entra":
        principal = entra_principal(request, settings.entra_tenant_id, settings.entra_client_id)
        user = db.get(User, principal.id)
        if user is None:
            user = User(id=principal.id, email=principal.email, password_hash="entra", role=principal.role)
            db.add(user)
        elif user.password_hash != "entra" or not user.active:
            raise HTTPException(403, "Account is not available")
        else:
            user.email = principal.email
            user.role = principal.role
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            # Never bind an Entra identity to a local or unrelated account by email.
            raise HTTPException(403, "Account identity is already registered") from None
        return user

    token_hash = _session_hash(request)
    if token_hash:
        user = db.scalar(
            select(User)
            .join(LoginSession)
            .where(LoginSession.token_hash == token_hash, LoginSession.expires_at > _now(), User.active.is_(True),
                   User.password_hash != "entra")
        )
        if user is not None:
            return user
    raise HTTPException(401, "Sign in to continue")


def require_operator(user: User = Depends(current_user), _: None = Depends(require_browser_origin)) -> User:
    if user.role not in ("admin", "operator"):
        raise HTTPException(403, "Operator access required")
    return user


def _reserve_login_attempt(request: Request) -> None:
    ip = request.client.host if request.client else "unknown"
    now = time.monotonic()
    with _LOGIN_LOCK:
        while _LOGIN_ATTEMPTS and now - _LOGIN_ATTEMPTS[0][0] >= 60:
            _, old_ip = _LOGIN_ATTEMPTS.popleft()
            _ATTEMPTS_BY_IP[old_ip] -= 1
            if not _ATTEMPTS_BY_IP[old_ip]:
                del _ATTEMPTS_BY_IP[old_ip]
        if len(_LOGIN_ATTEMPTS) >= 60 or _ATTEMPTS_BY_IP[ip] >= 12:
            raise HTTPException(429, "Too many sign-in attempts", headers={"Retry-After": "60"})
        if not _LOGIN_SLOTS.acquire(blocking=False):
            raise HTTPException(429, "Sign-in is busy", headers={"Retry-After": "1"})
        _LOGIN_ATTEMPTS.append((now, ip))
        _ATTEMPTS_BY_IP[ip] += 1


router = APIRouter(prefix="/auth")


@router.get("/config")
def auth_config():
    return {"provider": get_settings().auth_provider}


@router.post("/login", response_model=UserResponse, dependencies=[Depends(require_browser_origin)])
def login(payload: LoginRequest, request: Request, response: Response, db: Session = Depends(get_db)):
    if get_settings().auth_provider != "local":
        raise HTTPException(403, "Use Microsoft Entra sign-in")
    _reserve_login_attempt(request)
    try:
        user = db.scalar(select(User).where(User.email == payload.email.strip().casefold()))
        valid_password = _validate_password(user if user and user.password_hash != "entra" else None,
                                            payload.password.get_secret_value())
    finally:
        _LOGIN_SLOTS.release()
    if not valid_password or user is None or not user.active:
        raise HTTPException(401, "Invalid email or password")

    settings = get_settings()
    token = secrets.token_urlsafe(32)
    expires_in = timedelta(hours=settings.auth_session_hours)
    now = _now()
    db.execute(delete(LoginSession).where(LoginSession.expires_at <= now))
    previous_session = _session_hash(request)
    if previous_session:
        db.execute(delete(LoginSession).where(LoginSession.token_hash == previous_session))
    db.add(LoginSession(
        token_hash=hashlib.sha256(token.encode("ascii")).hexdigest(),
        user_id=user.id,
        expires_at=now + expires_in,
    ))
    db.commit()
    response.set_cookie(_COOKIE, token, max_age=int(expires_in.total_seconds()), secure=settings.auth_cookie_secure,
                        httponly=True, samesite="lax")
    return user


@router.get("/me", response_model=UserResponse)
def me(user: User = Depends(current_user)):
    return user


@router.post("/logout", status_code=204, dependencies=[Depends(require_browser_origin)])
def logout(request: Request, response: Response, db: Session = Depends(get_db)):
    if get_settings().auth_provider != "local":
        raise HTTPException(409, "Sign out through /.auth/logout")
    token_hash = _session_hash(request)
    if token_hash:
        db.execute(delete(LoginSession).where(LoginSession.token_hash == token_hash))
        db.commit()
    response.delete_cookie(_COOKIE, secure=get_settings().auth_cookie_secure, httponly=True, samesite="lax")
