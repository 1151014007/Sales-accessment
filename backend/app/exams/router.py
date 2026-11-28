from uuid import UUID

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from app.auth.service import get_actor
from app.contracts import Actor
from app.exams.applications import ApplicationService
from app.exams.eligibility import EligibilityService

router = APIRouter(prefix="/api/v1", tags=["exams"])


def eligibility_service(request: Request) -> EligibilityService:
    return EligibilityService(request.app.state.db, request.app.state.settings,
                              request.app.state.clock)


def applications(request: Request) -> ApplicationService:
    return ApplicationService(request.app.state.db, request.app.state.settings,
                              request.app.state.clock)


def public_eligibility(result) -> dict:
    return {
        "can_apply": result.can_apply,
        "reasons": result.reasons,
        "registered_hours": result.registered_hours,
        "first_exam_wait_hours": result.first_exam_wait_hours,
        "retake_wait_hours": result.retake_wait_hours,
        "completed": result.completed,
        "required": result.required,
        "next_apply_at": result.next_apply_at.isoformat() if result.next_apply_at else None,
        "enrolled_bank": result.enrolled_bank,
        "active_application": result.active_application,
        "last_failed_decision_at": (result.last_failed_decision_at.isoformat()
                                    if result.last_failed_decision_at else None),
    }


@router.get("/exams/eligibility")
async def eligibility(request: Request, actor: Actor = Depends(get_actor)):
    result = await eligibility_service(request).evaluate(actor.user_id,
                                                         request.app.state.clock.now())
    return public_eligibility(result)


class ApplyBody(BaseModel):
    idempotency_key: str = Field(min_length=1, max_length=160)


@router.post("/exam-applications", status_code=201)
async def apply_exam(request: Request, body: ApplyBody, actor: Actor = Depends(get_actor)):
    result = await applications(request).apply(actor, body.idempotency_key)
    return result


@router.get("/exam-applications")
async def my_applications(request: Request, actor: Actor = Depends(get_actor)):
    return await applications(request).list_own(actor)


@router.get("/exams/{paper_id}")
async def my_paper(request: Request, paper_id: UUID, actor: Actor = Depends(get_actor)):
    return await applications(request).learner_paper(actor, paper_id)


# --- 管理员 -----------------------------------------------------------------

@router.get("/admin/exam-applications")
async def admin_applications(request: Request, actor: Actor = Depends(get_actor),
                             status: str | None = None):
    return await applications(request).admin_list(actor, status)


class ApproveBody(BaseModel):
    idempotency_key: str = Field(min_length=1, max_length=160)


class RejectBody(BaseModel):
    reason: str = Field(min_length=2, max_length=1000)


@router.post("/admin/exam-applications/{application_id}/approve")
async def approve_application(request: Request, application_id: UUID, body: ApproveBody,
                              actor: Actor = Depends(get_actor)):
    return await applications(request).approve(actor, application_id, body.idempotency_key)


@router.post("/admin/exam-applications/{application_id}/reject")
async def reject_application(request: Request, application_id: UUID, body: RejectBody,
                             actor: Actor = Depends(get_actor)):
    return await applications(request).reject(actor, application_id, body.reason)


@router.get("/admin/exams/{paper_id}")
async def admin_paper(request: Request, paper_id: UUID, actor: Actor = Depends(get_actor)):
    return await applications(request).admin_paper(actor, paper_id)


class RegenerateBody(BaseModel):
    idempotency_key: str = Field(min_length=1, max_length=160)


@router.post("/admin/exams/{paper_id}/regenerate")
async def regenerate_paper(request: Request, paper_id: UUID, body: RegenerateBody,
                           actor: Actor = Depends(get_actor)):
    return await applications(request).regenerate(actor, paper_id, body.idempotency_key)


class PaperQuestionPatch(BaseModel):
    expected_version: int
    stem: str | None = None
    grading_rubric: str | None = None
    reference_points: list[str] | None = None
    category: str | None = None


@router.patch("/admin/exams/{paper_id}/questions/{question_id}")
async def patch_paper_question(request: Request, paper_id: UUID, question_id: UUID,
                               body: PaperQuestionPatch, actor: Actor = Depends(get_actor)):
    patch = {k: v for k, v in body.model_dump().items() if v is not None}
    return await applications(request).patch_question(actor, paper_id, question_id, patch)


@router.post("/admin/exams/{paper_id}/publish")
async def publish_paper(request: Request, paper_id: UUID, actor: Actor = Depends(get_actor)):
    return await applications(request).publish(actor, paper_id)
