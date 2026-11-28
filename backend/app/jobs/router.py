from uuid import UUID

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from app.auth.service import get_actor
from app.contracts import Actor
from app.jobs.service import JobService

router = APIRouter(prefix="/api/v1", tags=["jobs"])


def service(request: Request) -> JobService:
    return JobService(request.app.state.db, request.app.state.settings,
                      request.app.state.clock)


@router.get("/jobs/{job_id}")
async def job_state(request: Request, job_id: UUID, actor: Actor = Depends(get_actor)):
    return await service(request).get(actor, job_id)


@router.get("/admin/jobs")
async def admin_jobs(request: Request, actor: Actor = Depends(get_actor),
                     state: str | None = None, kind: str | None = None):
    return await service(request).list_admin(actor, state, kind)


@router.get("/admin/jobs/{job_id}/calls")
async def admin_job_calls(request: Request, job_id: UUID, actor: Actor = Depends(get_actor)):
    return await service(request).list_calls(actor, job_id)


@router.post("/admin/jobs/{job_id}/reprocess")
async def admin_job_reprocess(request: Request, job_id: UUID, actor: Actor = Depends(get_actor)):
    return await service(request).reprocess(actor, job_id)


class ReconcileBody(BaseModel):
    call_id: UUID
    decision: str = Field(pattern="^(not_charged|charged_no_result)$")
    note: str = Field(min_length=12, max_length=1000)


@router.post("/admin/jobs/{job_id}/reconcile")
async def admin_job_reconcile(request: Request, job_id: UUID, body: ReconcileBody,
                              actor: Actor = Depends(get_actor)):
    return await service(request).reconcile(actor, job_id, body.call_id, body.decision, body.note)
