from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field

from app.auth.service import AuthService, get_actor
from app.contracts import Actor

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


class RegisterBody(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=8, max_length=200)
    display_name: str = Field(default="", max_length=120)

    model_config = {"extra": "ignore"}  # role/registered_at 等字段一律忽略


class LoginBody(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=200)


def service(request: Request) -> AuthService:
    return AuthService(request.app.state.db, request.app.state.settings, request.app.state.clock)


def set_session_cookies(response: Response, request: Request, token: str, csrf: str):
    cfg = request.app.state.settings
    response.set_cookie(cfg.cookie_session_name, token, max_age=14 * 86400, httponly=True,
                        secure=cfg.cookie_secure, samesite="lax", path="/")
    response.set_cookie(cfg.cookie_csrf_name, csrf, max_age=14 * 86400, httponly=False,
                        secure=cfg.cookie_secure, samesite="lax", path="/")


@router.post("/register", status_code=201)
async def register(body: RegisterBody, request: Request, response: Response):
    user = await service(request).register(body.username, body.password, body.display_name)
    return user


@router.post("/login")
async def login(body: LoginBody, request: Request, response: Response):
    svc = service(request)
    user = await svc.authenticate(body.username, body.password)
    token, csrf = await svc.create_session(user.id)
    set_session_cookies(response, request, token, csrf)
    return {"user": {"id": str(user.id), "username": user.username,
                     "display_name": user.display_name, "role": user.role}}


@router.post("/logout")
async def logout(request: Request, response: Response, actor: Actor = Depends(get_actor)):
    await service(request).revoke_session(request)
    cfg = request.app.state.settings
    response.delete_cookie(cfg.cookie_session_name, path="/")
    response.delete_cookie(cfg.cookie_csrf_name, path="/")
    return {"ok": True}


@router.get("/me")
async def me(request: Request, actor: Actor = Depends(get_actor)):
    return await service(request).me(actor)
