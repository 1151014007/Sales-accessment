from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.auth.service import get_actor
from app.contracts import Actor, DomainError, require_admin
from app.jobs.service import JobService, public_job
from app.knowledge.models import KnowledgeItem
from app.questions.service import QuestionService

admin_router = APIRouter(prefix="/api/v1/admin", tags=["admin-banks"])
learner_router = APIRouter(prefix="/api/v1", tags=["banks"])


def service(request: Request) -> QuestionService:
    return QuestionService(request.app.state.db, request.app.state.settings,
                           request.app.state.clock)


class BankCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class QuestionCreate(BaseModel):
    stem: str
    options: dict
    correct_option: str
    explanation: str
    source_refs: list
    category: str = ""
    difficulty: str = "medium"


class QuestionPatch(BaseModel):
    expected_version: int
    stem: str | None = None
    options: dict | None = None
    correct_option: str | None = None
    explanation: str | None = None
    source_refs: list | None = None
    category: str | None = None
    difficulty: str | None = None


class GenerateBody(BaseModel):
    knowledge_item_ids: list[UUID] = Field(min_length=1, max_length=64)
    count: int = Field(ge=1)
    idempotency_key: str = Field(min_length=1, max_length=160)


@admin_router.post("/banks/drafts", status_code=201)
async def create_bank(request: Request, body: BankCreate, actor: Actor = Depends(get_actor)):
    return await service(request).create_bank(actor, body.name)


@admin_router.get("/banks")
async def list_banks(request: Request, actor: Actor = Depends(get_actor)):
    return await service(request).list_banks(actor)


@admin_router.get("/banks/{bank_id}")
async def get_bank(request: Request, bank_id: UUID, actor: Actor = Depends(get_actor)):
    return await service(request).get_bank(actor, bank_id)


@admin_router.post("/banks/{bank_id}/questions", status_code=201)
async def add_question(request: Request, bank_id: UUID, body: QuestionCreate,
                       actor: Actor = Depends(get_actor)):
    return await service(request).add_question(actor, bank_id, body.model_dump())


@admin_router.patch("/questions/{question_id}")
async def patch_question(request: Request, question_id: UUID, body: QuestionPatch,
                         actor: Actor = Depends(get_actor)):
    patch = {k: v for k, v in body.model_dump().items() if v is not None}
    return await service(request).patch_question(actor, question_id, patch)


@admin_router.delete("/questions/{question_id}")
async def delete_question(request: Request, question_id: UUID, actor: Actor = Depends(get_actor)):
    return await service(request).delete_question(actor, question_id)


@admin_router.post("/banks/{bank_id}/publish")
async def publish_bank(request: Request, bank_id: UUID, actor: Actor = Depends(get_actor)):
    return await service(request).publish(actor, bank_id)


@admin_router.post("/banks/{bank_id}/retire")
async def retire_bank(request: Request, bank_id: UUID, actor: Actor = Depends(get_actor)):
    return await service(request).retire(actor, bank_id)


@admin_router.post("/banks/{bank_id}/generate")
async def generate_questions(request: Request, bank_id: UUID, body: GenerateBody,
                             actor: Actor = Depends(get_actor)):
    """选择资料分小批生成选择题草稿；批量上限由配置约束，禁止自动大规模生成。"""
    require_admin(actor)
    cfg = request.app.state.settings
    if body.count > cfg.generate_batch_max_questions:
        raise DomainError(422, "batch_too_large",
                          f"单次生成最多 {cfg.generate_batch_max_questions} 题")
    db = request.app.state.db
    jobs = JobService(db, cfg, request.app.state.clock)
    async with db.session() as session:
        from app.questions.models import BankVersion

        bank = await session.get(BankVersion, bank_id)
        if bank is None:
            raise DomainError(404, "bank_not_found", "题库不存在")
        if bank.status != "draft":
            raise DomainError(409, "bank_frozen", "已发布题库不能再生成草稿")
        items = list(await session.scalars(
            select(KnowledgeItem).where(KnowledgeItem.id.in_(body.knowledge_item_ids),
                                        KnowledgeItem.status == "active")))
        if not items:
            raise DomainError(422, "no_evidence", "所选资料不存在或已停用")
        evidence = [{
            "item_id": str(item.id),
            "source_locator": item.source_locator,
            "question": item.question,
            "answer": item.answer,
            "version": item.version,
        } for item in items]
        # 与资料校验同一事务入队，避免孤儿任务
        job = await jobs.enqueue(
            session, actor.user_id, "generate_questions",
            {"bank_id": str(bank_id), "count": body.count, "evidence": evidence},
            body.idempotency_key,
        )
    return public_job(job)


# --- 学员自由浏览（含答案与解析；正式考试另走无答案 DTO） -------------------

@learner_router.get("/banks")
async def learner_banks(request: Request, actor: Actor = Depends(get_actor)):
    return await service(request).learner_banks(actor)


@learner_router.get("/banks/{bank_id}/questions")
async def learner_questions(request: Request, bank_id: UUID, actor: Actor = Depends(get_actor),
                            page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
                            keyword: str | None = None, category: str | None = None):
    return await service(request).learner_questions(actor, bank_id, page, page_size,
                                                    keyword, category)
