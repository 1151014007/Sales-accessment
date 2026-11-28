from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field

from app.auth.service import get_actor
from app.contracts import Actor
from app.learning.service import PracticeService

router = APIRouter(prefix="/api/v1/learning", tags=["learning"])


def service(request: Request) -> PracticeService:
    return PracticeService(request.app.state.db, request.app.state.settings,
                           request.app.state.clock)


class AnswerBody(BaseModel):
    selected_option: str = Field(min_length=1, max_length=1)
    idempotency_key: str = Field(min_length=1, max_length=160)


@router.post("/start")
async def start(request: Request, actor: Actor = Depends(get_actor)):
    return await service(request).start(actor)


@router.post("/questions/{question_id}/answer")
async def answer_question(request: Request, question_id: UUID, body: AnswerBody,
                          actor: Actor = Depends(get_actor)):
    feedback = await service(request).answer(actor, question_id, body.selected_option,
                                             body.idempotency_key)
    return {
        "question_id": str(feedback.question_id),
        "selected_option": feedback.selected_option,
        "is_correct": feedback.is_correct,
        "correct_option": feedback.correct_option,
        "explanation": feedback.explanation,
        "attempt_count": feedback.attempt_count,
        "progress": feedback.progress,
    }


@router.get("/progress")
async def progress(request: Request, actor: Actor = Depends(get_actor)):
    return await service(request).progress(actor)


@router.get("/wrong-questions")
async def wrong_questions(request: Request, actor: Actor = Depends(get_actor),
                          page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100)):
    return await service(request).wrong_questions(actor, page, page_size)
