from uuid import UUID

from fastapi import APIRouter, Depends, File, Query, Request, UploadFile
from pydantic import BaseModel, Field

from app.auth.service import get_actor
from app.contracts import Actor
from app.knowledge.service import KnowledgeService

router = APIRouter(prefix="/api/v1/admin", tags=["admin-knowledge"])


def service(request: Request) -> KnowledgeService:
    return KnowledgeService(request.app.state.db, request.app.state.settings,
                            request.app.state.clock, embedder=request.app.state.embedder)


@router.post("/imports/preview")
async def import_preview(request: Request, actor: Actor = Depends(get_actor),
                         file: UploadFile = File(...)):
    data = await file.read()
    return await service(request).preview(actor, file.filename or "", data)


@router.get("/imports")
async def import_list(request: Request, actor: Actor = Depends(get_actor)):
    return await service(request).list_batches(actor)


@router.post("/imports/{batch_id}/commit")
async def import_commit(request: Request, batch_id: UUID, actor: Actor = Depends(get_actor)):
    return await service(request).commit(actor, batch_id)


class ReindexBody(BaseModel):
    item_ids: list[UUID] = Field(default_factory=list)
    include_keyword: bool = False


@router.post("/knowledge/reindex")
async def knowledge_reindex(request: Request, body: ReindexBody,
                            actor: Actor = Depends(get_actor)):
    """管理员重建向量索引：按资料 ID+版本派发，排队/失败/已索引状态可见。"""
    return await service(request).reindex(actor, body.item_ids or None, body.include_keyword)


@router.get("/knowledge")
async def knowledge_list(request: Request, actor: Actor = Depends(get_actor),
                         page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
                         status: str | None = None, keyword: str | None = None):
    return await service(request).list_items(actor, page, page_size, status, keyword)


class KnowledgePatch(BaseModel):
    expected_version: int
    status: str | None = None
    question: str | None = None
    answer: str | None = None
    category: str | None = None
    intent: str | None = None
    content_type: str | None = None
    source_label: str | None = None
    tags: list[str] | None = None


@router.patch("/knowledge/{item_id}")
async def knowledge_patch(request: Request, item_id: UUID, body: KnowledgePatch,
                          actor: Actor = Depends(get_actor)):
    patch = {k: v for k, v in body.model_dump().items() if v is not None}
    return await service(request).patch_item(actor, item_id, patch)
