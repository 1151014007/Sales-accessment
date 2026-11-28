from contextlib import asynccontextmanager
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.auth.router import router as auth_router
from app.chat.router import router as chat_router
from app.contracts import DomainError
from app.core.clock import Clock
from app.core.config import get_settings
from app.core.db import Database
from app.core.router import router as settings_router
from app.exams.router import router as exams_router
from app.jobs.router import router as jobs_router
from app.jobs.worker import default_chat, default_search
from app.knowledge.router import router as knowledge_router
from app.learning.router import router as learning_router
from app.questions.router import admin_router as banks_admin_router
from app.questions.router import learner_router as banks_learner_router


def default_embedder(cfg):
    """云开启且向量 Key 已配置时使用真实硅基流动适配器；否则 None（关键词降级）。"""
    if cfg.embedding_configured and cfg.cloud_enabled:
        from app.providers.embeddings import SiliconFlowEmbedder

        return SiliconFlowEmbedder(cfg)
    return None


def create_app(cfg=None, db=None, clock=None, embedder=..., chat=..., search=...):
    cfg = cfg or get_settings()
    cfg.validate_runtime()
    database = db or Database(cfg.database_url)
    time_source = clock or Clock()
    if embedder is ...:
        embedder = default_embedder(cfg)
    if chat is ...:
        chat = default_chat(cfg)
    if search is ...:
        search = default_search(cfg)

    @asynccontextmanager
    async def lifespan(app):
        yield
        if db is None:
            await database.close()

    app = FastAPI(title="电商导购培训平台", version="0.1.0", lifespan=lifespan)
    app.state.settings, app.state.db, app.state.clock = cfg, database, time_source
    app.state.embedder = embedder
    app.state.chat = chat
    app.state.search = search
    app.add_middleware(
        CORSMiddleware, allow_origins=cfg.cors_origins.split(","), allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "DELETE", "PATCH"],
        allow_headers=["Content-Type", "X-CSRF-Token", "Idempotency-Key"],
    )

    @app.middleware("http")
    async def request_context(request: Request, call_next):
        request_id = uuid4().hex[:16]
        request.state.request_id = request_id
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "private, no-store"
        return response

    def error_body(request: Request, code: str, message: str, **extra) -> dict:
        return {"code": code, "message": message,
                "request_id": getattr(request.state, "request_id", ""), **extra}

    @app.exception_handler(DomainError)
    async def domain_error(request: Request, error: DomainError):
        return JSONResponse(error_body(request, error.code, error.message, **error.details),
                            status_code=error.status)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, error: RequestValidationError):
        return JSONResponse(
            error_body(request, "invalid_input", "输入格式或范围不正确",
                       fields=[str(e["loc"][-1]) for e in error.errors()]),
            status_code=422,
        )

    @app.get("/health/live")
    async def live():
        return {"status": "ok"}

    @app.get("/health/ready")
    async def ready():
        ok = await database.ready()
        return JSONResponse({"status": "ready" if ok else "unavailable"},
                            status_code=200 if ok else 503)

    app.include_router(auth_router)
    app.include_router(settings_router)
    app.include_router(knowledge_router)
    app.include_router(banks_admin_router)
    app.include_router(banks_learner_router)
    app.include_router(jobs_router)
    app.include_router(learning_router)
    app.include_router(exams_router)
    app.include_router(chat_router)
    return app


app = create_app()
