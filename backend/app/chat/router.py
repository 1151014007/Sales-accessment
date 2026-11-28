from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field

from app.auth.service import get_actor
from app.chat.service import ChatService
from app.contracts import Actor

router = APIRouter(prefix="/api/v1", tags=["chat"])


def service(request: Request) -> ChatService:
    return ChatService(request.app.state.db, request.app.state.settings,
                       request.app.state.clock)


class SessionCreate(BaseModel):
    title: str = Field(default="", max_length=120)


class MessagePost(BaseModel):
    content: str = Field(min_length=1, max_length=4000)
    client_message_id: str = Field(min_length=1, max_length=120)


@router.post("/chat/sessions", status_code=201)
async def create_session(request: Request, body: SessionCreate,
                         actor: Actor = Depends(get_actor)):
    return await service(request).create_session(actor, body.title)


@router.get("/chat/sessions")
async def list_sessions(request: Request, actor: Actor = Depends(get_actor)):
    return await service(request).list_sessions(actor)


@router.get("/chat/sessions/{session_id}/messages")
async def list_messages(request: Request, session_id: UUID, actor: Actor = Depends(get_actor),
                        page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=200)):
    return await service(request).list_messages(actor, session_id, page, page_size)


@router.post("/chat/sessions/{session_id}/messages", status_code=201)
async def post_message(request: Request, session_id: UUID, body: MessagePost,
                       actor: Actor = Depends(get_actor)):
    return await service(request).post_message(actor, session_id, body.content,
                                               body.client_message_id)


@router.get("/chat/messages/{message_id}")
async def get_message(request: Request, message_id: UUID, actor: Actor = Depends(get_actor)):
    return await service(request).get_message(actor, message_id)


@router.post("/chat/messages/{message_id}/flag-gap")
async def flag_gap(request: Request, message_id: UUID, actor: Actor = Depends(get_actor)):
    return await service(request).flag_gap(actor, message_id)


@router.get("/admin/chat/gaps")
async def admin_gaps(request: Request, actor: Actor = Depends(get_actor)):
    return await service(request).admin_gaps(actor)
