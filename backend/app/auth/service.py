from datetime import datetime, timedelta, timezone
import hmac
import secrets

from fastapi import Request
from sqlalchemy import select

from app.auth.models import Session, User
from app.contracts import Actor, DomainError
from app.core.clock import Clock
from app.core.db import Database
from app.core.security import digest_token, hash_password, verify_password

SESSION_TTL = timedelta(days=14)


class AuthService:
    def __init__(self, db: Database, cfg, clock: Clock):
        self.db, self.cfg, self.clock = db, cfg, clock

    async def register(self, username: str, password: str, display_name: str) -> dict:
        username = (username or "").strip()
        if not 3 <= len(username) <= 80 or not username.replace("_", "").replace("-", "").isalnum():
            raise DomainError(422, "invalid_username", "用户名需为3-80位字母、数字、下划线或连字符")
        if len(password or "") < 8:
            raise DomainError(422, "invalid_password", "密码至少8位")
        async with self.db.session() as session:
            exists = await session.scalar(select(User.id).where(User.username == username))
            if exists is not None:
                raise DomainError(409, "username_taken", "该用户名已被注册")
            row = User(
                username=username,
                password_hash=hash_password(password),
                display_name=(display_name or username).strip()[:120],
                role="learner",
                registered_at=self.clock.now(),
            )
            session.add(row)
            await session.flush()
            return public_user(row)

    async def authenticate(self, username: str, password: str) -> User:
        async with self.db.session() as session:
            row = await session.scalar(select(User).where(User.username == (username or "").strip()))
            if row is None or not verify_password(row.password_hash, password or ""):
                raise DomainError(401, "bad_credentials", "用户名或密码不正确")
            if not row.is_active:
                raise DomainError(403, "account_disabled", "账号已停用，请联系管理员")
            return row

    async def create_session(self, user_id) -> tuple[str, str]:
        token = secrets.token_urlsafe(32)
        csrf = secrets.token_urlsafe(32)
        secret = self.cfg.session_secret.get_secret_value()
        async with self.db.session() as session:
            session.add(Session(
                digest=digest_token(secret, token),
                user_id=user_id,
                csrf_digest=digest_token(secret, csrf),
                expires_at=self.clock.now() + SESSION_TTL,
            ))
        return token, csrf

    async def revoke_session(self, request: Request):
        token = request.cookies.get(self.cfg.cookie_session_name, "")
        if not token:
            return
        secret = self.cfg.session_secret.get_secret_value()
        async with self.db.session() as session:
            row = await session.get(Session, digest_token(secret, token))
            if row is not None:
                await session.delete(row)

    async def me(self, actor: Actor) -> dict:
        async with self.db.session() as session:
            row = await session.get(User, actor.user_id)
            if row is None:
                raise DomainError(401, "unauthenticated", "请先登录")
            return public_user(row)


def public_user(row: User) -> dict:
    return {
        "id": str(row.id),
        "username": row.username,
        "display_name": row.display_name,
        "role": row.role,
        "registered_at": row.registered_at.isoformat(),
    }


async def get_actor(request: Request) -> Actor:
    cfg = request.app.state.settings
    token = request.cookies.get(cfg.cookie_session_name, "")
    if not token:
        raise DomainError(401, "unauthenticated", "请先登录")
    secret = cfg.session_secret.get_secret_value()
    clock: Clock = request.app.state.clock
    async with request.app.state.db.session() as db:
        session = await db.get(Session, digest_token(secret, token))
        if session is None or session.expires_at <= clock.now():
            raise DomainError(401, "unauthenticated", "登录已过期，请重新登录")
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            csrf = request.headers.get("X-CSRF-Token", "")
            cookie_csrf = request.cookies.get(cfg.cookie_csrf_name, "")
            if not csrf or not hmac.compare_digest(csrf, cookie_csrf) or not hmac.compare_digest(
                digest_token(secret, csrf), session.csrf_digest
            ):
                raise DomainError(403, "csrf_invalid", "请求已失效，请刷新后重试")
        user = await db.get(User, session.user_id)
        if user is None or not user.is_active:
            raise DomainError(401, "unauthenticated", "账号不可用，请重新登录")
        return Actor(user.id, user.role)


async def bootstrap_admin(db: Database, cfg) -> dict:
    """管理员由独立初始化创建；重复执行不换密码、不重复建号。"""
    username = cfg.bootstrap_admin_username
    password = cfg.bootstrap_admin_password.get_secret_value()
    if not password:
        raise DomainError(422, "admin_password_missing", "请先在 .env 中生成 BOOTSTRAP_ADMIN_PASSWORD")
    async with db.session() as session:
        row = await session.scalar(select(User).where(User.username == username))
        if row is not None:
            return {"created": False, "username": row.username, "password_hash": row.password_hash}
        row = User(
            username=username,
            password_hash=hash_password(password),
            display_name="管理员",
            role="admin",
            registered_at=datetime.now(timezone.utc),
        )
        session.add(row)
        await session.flush()
        return {"created": True, "username": row.username, "password_hash": row.password_hash}
