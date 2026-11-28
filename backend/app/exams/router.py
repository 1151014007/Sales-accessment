from fastapi import APIRouter, Depends, Request

from app.auth.service import get_actor
from app.contracts import Actor
from app.exams.eligibility import EligibilityService

router = APIRouter(prefix="/api/v1/exams", tags=["exams"])


def eligibility_service(request: Request) -> EligibilityService:
    return EligibilityService(request.app.state.db, request.app.state.settings,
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


@router.get("/eligibility")
async def eligibility(request: Request, actor: Actor = Depends(get_actor)):
    result = await eligibility_service(request).evaluate(actor.user_id,
                                                         request.app.state.clock.now())
    return public_eligibility(result)
