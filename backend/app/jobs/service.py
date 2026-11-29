"""轻量 SQL 任务服务：入队幂等、租约、账本、预算与人工结算。"""
from dataclasses import dataclass
from datetime import datetime, time, timedelta
import hashlib
import json
from uuid import UUID

from sqlalchemy import func, select, text

from app.contracts import Actor, DomainError, require_admin
from app.core.clock import Clock
from app.core.db import Database
from app.jobs.models import AICall, AIJob, AuditEvent

# kind -> 调用类别；全部是真实外部调用，入队即受云开关与预算约束
JOB_CATEGORIES = {
    "generate_questions": "text",
    "generate_exam_questions": "text",
    "chat_reply": "text",
    "embed_knowledge": "embedding",
    "web_search": "search",
}
ACTIVE_STATES = ("queued", "running")
REUSABLE_STATES = ("queued", "running", "succeeded", "needs_check")
UNKNOWN_TOKEN_RESERVE = 3000  # token 用量未知时的保守占用


def canonical(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest(value) -> str:
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def public_job(row: AIJob) -> dict:
    return {
        "id": str(row.id),
        "owner_id": str(row.owner_id),
        "kind": row.kind,
        "state": row.state,
        "input_hash": row.input_hash,
        "result": row.result or {},
        "error_code": row.error_code,
        "error_message": row.error_message,
        "has_response": row.response is not None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def public_call(row: AICall) -> dict:
    return {
        "id": str(row.id),
        "job_id": str(row.job_id),
        "category": row.category,
        "state": row.state,
        "request_key": row.request_key,
        "provider_usage": row.provider_usage or {},
        "held_tokens": row.held_tokens,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "resolved_at": row.resolved_at.isoformat() if row.resolved_at else None,
    }


@dataclass(frozen=True)
class Lease:
    job_id: UUID
    worker_id: str
    fence: int


class JobService:
    def __init__(self, db: Database, cfg, clock: Clock):
        self.db, self.cfg, self.clock = db, cfg, clock

    def provider_config_hash(self) -> str:
        return digest({
            "profile": self.cfg.aliyun_api_profile,
            "chat_base": self.cfg.dashscope_base_url,
            "chat_model": self.cfg.answer_model,
            "embedding_base": self.cfg.text_embedding_base_url,
            "embedding_model": self.cfg.text_embedding_model,
            "embedding_dim": self.cfg.text_embedding_dimension,
            "search_provider": self.cfg.web_search_provider,
            "search_model": self.cfg.web_search_model if self.cfg.web_search_provider == "aliyun" else None,
            "search_base": (self.cfg.dashscope_base_url if self.cfg.web_search_provider == "aliyun"
                            else self.cfg.tavily_base_url),
        })

    # --- 入队 ---------------------------------------------------------------

    async def usage_today(self, session) -> tuple[int, int]:
        day_start = datetime.combine(self.clock.now().date(), time.min, tzinfo=self.clock.now().tzinfo)
        rows = list(await session.scalars(select(AICall).where(AICall.created_at >= day_start)))
        tokens = 0
        for call in rows:
            usage = call.provider_usage or {}
            tokens += int(usage.get("total_tokens") or call.held_tokens or UNKNOWN_TOKEN_RESERVE)
        return len(rows), tokens

    async def enqueue(self, session, owner_id: UUID, kind: str, input_snapshot: dict,
                      idempotency_key: str) -> AIJob:
        """在调用方事务内入队：业务对象与任务同一提交，worker 只能看到已提交业务。"""
        if kind not in JOB_CATEGORIES:
            raise DomainError(422, "invalid_kind", "未知任务类型")
        if not idempotency_key or len(idempotency_key) > 160:
            raise DomainError(422, "idempotency_required", "需要有效的幂等键")
        input_hash = digest({"kind": kind, "input": input_snapshot})
        config_hash = self.provider_config_hash()
        existing = await session.scalar(
            select(AIJob).where(AIJob.owner_id == owner_id, AIJob.kind == kind,
                                AIJob.idempotency_key == idempotency_key))
        if existing is not None:
            if existing.input_hash != input_hash:
                raise DomainError(409, "idempotency_conflict", "相同幂等键对应的任务输入不同")
            return existing
        # 相同输入命中未完结或已成功的任务：直接复用检查点，不新派发
        duplicate = await session.scalar(
            select(AIJob).where(AIJob.kind == kind, AIJob.input_hash == input_hash,
                                AIJob.state.in_(REUSABLE_STATES))
            .order_by(AIJob.created_at.desc()).limit(1))
        if duplicate is not None:
            return duplicate
        if not self.cfg.cloud_enabled:
            raise DomainError(409, "cloud_disabled", "云模型调用尚未启用")
        calls_today, tokens_today = await self.usage_today(session)
        if calls_today + 1 > self.cfg.cloud_daily_call_limit:
            raise DomainError(409, "budget_exceeded", "今日调用次数已达内部限额")
        if tokens_today + UNKNOWN_TOKEN_RESERVE > self.cfg.cloud_daily_token_limit:
            raise DomainError(409, "budget_exceeded", "今日 token 预算已达内部限额")
        job = AIJob(
            owner_id=owner_id, kind=kind, idempotency_key=idempotency_key,
            input_hash=input_hash, input_snapshot=input_snapshot,
            provider_config_hash=config_hash, state="queued",
        )
        session.add(job)
        await session.flush()
        return job

    async def enqueue_detached(self, owner_id: UUID, kind: str, input_snapshot: dict,
                               idempotency_key: str) -> AIJob:
        """脚本/探针用：独立事务入队（无伴随业务对象）。"""
        async with self.db.session() as session:
            return await self.enqueue(session, owner_id, kind, input_snapshot,
                                      idempotency_key)

    # --- 查询 ---------------------------------------------------------------

    async def owned_row(self, session, actor: Actor, job_id: UUID) -> AIJob:
        row = await session.get(AIJob, job_id)
        if row is None or (row.owner_id != actor.user_id and not actor.is_admin):
            raise DomainError(404, "job_not_found", "任务不存在")
        return row

    async def get(self, actor: Actor, job_id: UUID) -> dict:
        async with self.db.session() as session:
            return public_job(await self.owned_row(session, actor, job_id))

    async def list_admin(self, actor: Actor, state: str | None = None,
                         kind: str | None = None) -> dict:
        require_admin(actor)
        async with self.db.session() as session:
            stmt = select(AIJob)
            if state:
                stmt = stmt.where(AIJob.state == state)
            if kind:
                stmt = stmt.where(AIJob.kind == kind)
            rows = list(await session.scalars(
                stmt.order_by(AIJob.created_at.desc()).limit(200)))
            return {"items": [public_job(r) for r in rows]}

    async def list_calls(self, actor: Actor, job_id: UUID) -> dict:
        require_admin(actor)
        async with self.db.session() as session:
            await self.owned_row(session, actor, job_id)
            rows = list(await session.scalars(
                select(AICall).where(AICall.job_id == job_id).order_by(AICall.created_at)))
            return {"items": [public_call(r) for r in rows]}

    async def audit(self, session, actor_id, action: str, entity_type: str,
                    entity_id: UUID | None, data: dict):
        session.add(AuditEvent(actor_id=actor_id, action=action, entity_type=entity_type,
                               entity_id=entity_id, data=data))

    # --- worker 原语 --------------------------------------------------------

    async def claim(self, worker_id: str) -> Lease | None:
        async with self.db.session() as session:
            now = self.clock.now()
            expired = list(await session.scalars(
                select(AIJob).where(AIJob.state == "running", AIJob.lease_until <= now)
                .limit(10).with_for_update(skip_locked=True)))
            for job in expired:
                dispatched = await session.scalar(
                    select(func.count()).select_from(AICall)
                    .where(AICall.job_id == job.id, AICall.state == "dispatched"))
                if dispatched:
                    # 已派发但结果未知：绝不自动重发
                    await session.execute(
                        AICall.__table__.update().where(
                            AICall.job_id == job.id, AICall.state == "dispatched")
                        .values(state="unknown", resolved_at=now))
                    job.state = "needs_check"
                    job.error_code = "provider_result_unknown"
                else:
                    job.state = "queued"
                job.worker_id, job.lease_until = None, None
            running = await session.scalar(
                select(func.count()).select_from(AIJob)
                .where(AIJob.state == "running", AIJob.lease_until > now))
            if running >= self.cfg.cloud_max_concurrency:
                return None
            candidate = await session.scalar(
                select(AIJob).where(AIJob.state == "queued")
                .order_by(AIJob.created_at).limit(1).with_for_update(skip_locked=True))
            if candidate is None:
                return None
            candidate.fence += 1
            candidate.state = "running"
            candidate.worker_id = worker_id
            candidate.lease_until = now + timedelta(seconds=self.cfg.job_lease_seconds)
            await session.flush()
            return Lease(candidate.id, worker_id, candidate.fence)

    async def check_lease(self, session, lease: Lease) -> AIJob:
        row = await session.scalar(select(AIJob).where(AIJob.id == lease.job_id).with_for_update())
        now = self.clock.now()
        if (row is None or row.fence != lease.fence or row.worker_id != lease.worker_id
                or row.state != "running" or row.lease_until is None or row.lease_until <= now):
            raise DomainError(409, "lease_lost", "任务处理权已失效")
        return row

    async def prepare_dispatch(self, lease: Lease, input_hash: str,
                               category: str | None = None) -> tuple[UUID, str]:
        """派发前在同一事务内原子核查并占用预算：云开关、当日次数与 token。

        覆盖所有子调用（text/embedding/search/第二次 LLM）与已排队任务：
        账本以 AICall 行计数，排队的任务派发时同样受此闸门约束。
        """
        async with self.db.session() as session:
            await session.execute(
                text("SELECT pg_advisory_xact_lock(hashtext(:scope))"),
                {"scope": self.db.schema + ":cloud-budget"},
            )
            job = await self.check_lease(session, lease)
            if not self.cfg.cloud_enabled:
                raise DomainError(409, "cloud_disabled", "派发时云调用已关闭，未发送请求")
            calls_today, tokens_today = await self.usage_today(session)
            if calls_today + 1 > self.cfg.cloud_daily_call_limit:
                raise DomainError(409, "budget_exceeded", "派发时今日调用次数已达内部限额")
            if tokens_today + UNKNOWN_TOKEN_RESERVE > self.cfg.cloud_daily_token_limit:
                raise DomainError(409, "budget_exceeded", "派发时今日 token 预算已达内部限额")
            if job.provider_config_hash != self.provider_config_hash():
                # 不按旧授权派发新请求；由 worker 将任务落为 config_changed 失败
                raise DomainError(409, "config_changed", "模型配置已改变，需要显式发起新任务")
            request_key = digest({"job": str(job.id), "input": input_hash,
                                  "category": category or ""})
            call = AICall(job_id=job.id,
                          category=category or JOB_CATEGORIES[job.kind],
                          request_key=request_key, state="dispatched",
                          held_tokens=UNKNOWN_TOKEN_RESERVE)
            session.add(call)
            await session.flush()
            return call.id, request_key

    async def record_success(self, lease: Lease, call_id: UUID, response: dict):
        async with self.db.session() as session:
            job = await self.check_lease(session, lease)
            call = await session.get(AICall, call_id)
            call.state = "succeeded"
            usage = response.get("usage", {}) if isinstance(response, dict) else {}
            call.provider_usage = usage if isinstance(usage, dict) else {}
            call.resolved_at = self.clock.now()
            job.response = response

    async def record_failure(self, lease: Lease, call_id: UUID | None, state: str,
                             error_code: str, message: str = ""):
        """state: failed（确定性失败）或 needs_check（结果未知）。"""
        async with self.db.session() as session:
            job = await self.check_lease(session, lease)
            if call_id is not None:
                call = await session.get(AICall, call_id)
                if call is not None and call.state == "dispatched":
                    call.state = "unknown" if state == "needs_check" else "failed"
                    call.resolved_at = self.clock.now()
            job.state = state
            job.error_code = error_code
            job.error_message = message[:500]
            job.worker_id, job.lease_until = None, None

    async def resolve_call(self, lease: Lease, call_id: UUID, state: str,
                           usage: dict | None = None):
        """仅结算单次调用（embedding/search 等子调用），不改变任务状态。"""
        async with self.db.session() as session:
            await self.check_lease(session, lease)
            call = await session.get(AICall, call_id)
            if call is not None and call.state == "dispatched":
                call.state = state
                if usage:
                    call.provider_usage = usage
                call.resolved_at = self.clock.now()

    async def save_progress(self, lease: Lease, patch: dict):
        """保存中间检查点（如已检索证据），供失败后本地重处理复用。"""
        async with self.db.session() as session:
            job = await self.check_lease(session, lease)
            job.result = {**(job.result or {}), **patch}

    async def finish(self, lease: Lease, state: str, result: dict | None = None,
                     error_code: str | None = None, error_message: str = ""):
        if state not in {"succeeded", "failed", "needs_check", "cancelled"}:
            raise ValueError("invalid terminal state")
        async with self.db.session() as session:
            job = await self.check_lease(session, lease)
            job.state = state
            if result is not None:
                job.result = result
            job.error_code = error_code
            job.error_message = error_message[:500]
            job.worker_id, job.lease_until = None, None
            await session.flush()

    async def heartbeat(self, lease: Lease):
        async with self.db.session() as session:
            job = await self.check_lease(session, lease)
            job.lease_until = self.clock.now() + timedelta(seconds=self.cfg.job_lease_seconds)

    # --- 管理员操作 ---------------------------------------------------------

    async def reprocess(self, actor: Actor, job_id: UUID) -> dict:
        """仅当失败任务已保存响应时允许本地重处理；不产生新的外部调用。"""
        require_admin(actor)
        async with self.db.session() as session:
            job = await session.scalar(select(AIJob).where(AIJob.id == job_id).with_for_update())
            if job is None:
                raise DomainError(404, "job_not_found", "任务不存在")
            if job.state != "failed" or job.response is None:
                raise DomainError(409, "reprocess_unavailable",
                                  "只有已保存响应的失败任务可以本地重处理")
            job.state = "queued"
            job.error_code, job.error_message = None, ""
            job.worker_id, job.lease_until = None, None
            await self.audit(session, actor.user_id, "job_reprocess", "ai_job", job.id,
                             {"kind": job.kind})
            await session.flush()
            await session.refresh(job)
            return public_job(job)

    async def reconcile(self, actor: Actor, job_id: UUID, call_id: UUID,
                        decision: str, note: str) -> dict:
        """未知调用的人工结算：依据账单明确 not_charged 或 charged_no_result。

        幂等：同一结论重复提交返回当前状态；已结算不可改判。
        """
        require_admin(actor)
        if decision not in {"not_charged", "charged_no_result"}:
            raise DomainError(422, "reconciliation_invalid", "结算结论只能是 not_charged 或 charged_no_result")
        note = (note or "").strip()
        if not 12 <= len(note) <= 1000:
            raise DomainError(422, "reconciliation_invalid", "需要至少12字的核对依据")
        target = "reconciled_free" if decision == "not_charged" else "reconciled_charged"
        async with self.db.session() as session:
            job = await session.scalar(select(AIJob).where(AIJob.id == job_id).with_for_update())
            if job is None:
                raise DomainError(404, "job_not_found", "任务不存在")
            call = await session.scalar(
                select(AICall).where(AICall.id == call_id, AICall.job_id == job.id).with_for_update())
            if call is None:
                raise DomainError(404, "call_not_found", "调用记录不存在")
            if call.state == target:
                return {"job": public_job(job), "call": public_call(call), "idempotent": True}
            if call.state != "unknown":
                raise DomainError(409, "reconciliation_conflict",
                                  "仅能核对未知调用，已确认结论不能改判")
            call.state = target
            call.resolved_at = self.clock.now()
            remaining = await session.scalar(
                select(func.count()).select_from(AICall)
                .where(AICall.job_id == job.id, AICall.state == "unknown"))
            if not remaining and job.state == "needs_check":
                job.state = "failed"
                job.error_code = "provider_reconciled"
                job.error_message = "未知调用已人工结算"
                job.worker_id, job.lease_until = None, None
            await self.audit(session, actor.user_id, "call_reconciled", "ai_call", call.id,
                             {"job_id": str(job.id), "decision": decision, "note": note,
                              "category": call.category})
            await session.flush()
            await session.refresh(job)
            await session.refresh(call)
            return {"job": public_job(job), "call": public_call(call), "idempotent": False}
