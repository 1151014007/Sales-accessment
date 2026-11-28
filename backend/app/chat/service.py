"""私有销售会话：会话/消息归属校验、client_message_id 幂等、任务入队。"""
from uuid import UUID

from sqlalchemy import func, select

from app.chat.models import ChatMessage, ChatSession
from app.contracts import Actor, DomainError, require_admin
from app.core.clock import Clock
from app.core.db import Database
from app.jobs.service import JobService


def public_session(row: ChatSession) -> dict:
    return {
        "id": str(row.id),
        "title": row.title,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "last_message_at": row.last_message_at.isoformat() if row.last_message_at else None,
    }


def public_message(row: ChatMessage) -> dict:
    return {
        "id": str(row.id),
        "session_id": str(row.session_id),
        "role": row.role,
        "content": row.content,
        "status": row.status,
        "answer_mode": row.answer_mode,
        "citations": row.citations or [],
        "web_status": row.web_status,
        "web_citations": row.web_citations or [],
        "retrieval_mode": row.retrieval_mode,
        "gap_flagged": row.gap_flagged,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


class ChatService:
    def __init__(self, db: Database, cfg, clock: Clock):
        self.db, self.cfg, self.clock = db, cfg, clock

    async def create_session(self, actor: Actor, title: str = "") -> dict:
        async with self.db.session() as session:
            row = ChatSession(user_id=actor.user_id, title=(title or "").strip()[:120])
            session.add(row)
            await session.flush()
            return public_session(row)

    async def list_sessions(self, actor: Actor) -> dict:
        async with self.db.session() as session:
            rows = list(await session.scalars(
                select(ChatSession).where(ChatSession.user_id == actor.user_id)
                .order_by(ChatSession.created_at.desc()).limit(100)))
            return {"items": [public_session(r) for r in rows]}

    async def _owned_session(self, session, actor: Actor, session_id: UUID) -> ChatSession:
        row = await session.get(ChatSession, session_id)
        if row is None or row.user_id != actor.user_id:
            raise DomainError(404, "session_not_found", "会话不存在")
        return row

    async def list_messages(self, actor: Actor, session_id: UUID,
                            page: int = 1, page_size: int = 50) -> dict:
        page = max(1, page)
        page_size = min(200, max(1, page_size))
        async with self.db.session() as session:
            await self._owned_session(session, actor, session_id)
            total = await session.scalar(
                select(func.count()).select_from(ChatMessage)
                .where(ChatMessage.session_id == session_id))
            rows = list(await session.scalars(
                select(ChatMessage).where(ChatMessage.session_id == session_id)
                .order_by(ChatMessage.created_at, ChatMessage.id)
                .offset((page - 1) * page_size).limit(page_size)))
            return {"items": [public_message(r) for r in rows], "total": total or 0,
                    "page": page, "page_size": page_size}

    async def post_message(self, actor: Actor, session_id: UUID, content: str,
                           client_message_id: str) -> dict:
        content = (content or "").strip()
        if not content:
            raise DomainError(422, "empty_content", "消息不能为空")
        if len(content) > self.cfg.chat_input_max_chars:
            raise DomainError(422, "content_too_long",
                              f"消息不能超过 {self.cfg.chat_input_max_chars} 字")
        if not client_message_id or len(client_message_id) > 120:
            raise DomainError(422, "idempotency_required", "需要有效的 client_message_id")
        async with self.db.session() as session:
            chat_session = await self._owned_session(session, actor, session_id)
            # client_message_id 幂等：刷新/重试不重复入队、不重复扣调用额度
            existing = await session.scalar(
                select(ChatMessage).where(ChatMessage.session_id == session_id,
                                          ChatMessage.client_message_id == client_message_id))
            if existing is not None:
                assistant = await session.scalar(
                    select(ChatMessage).where(
                        ChatMessage.session_id == session_id,
                        ChatMessage.client_message_id == f"{client_message_id}:reply"))
                job = None
                if assistant is not None and assistant.job_id is not None:
                    from app.jobs.models import AIJob
                    job = await session.get(AIJob, assistant.job_id)
                return {"user_message": public_message(existing),
                        "assistant_message_id": str(assistant.id) if assistant else None,
                        "job_id": str(job.id) if job else None, "idempotent": True}

            history_rows = list(await session.scalars(
                select(ChatMessage).where(ChatMessage.session_id == session_id,
                                          ChatMessage.status == "done")
                .order_by(ChatMessage.created_at.desc(), ChatMessage.id.desc())
                .limit(self.cfg.chat_history_messages)))
            history = [{"role": r.role, "content": r.content} for r in reversed(history_rows)]

            user_message = ChatMessage(
                session_id=session_id, user_id=actor.user_id, role="user",
                content=content, client_message_id=client_message_id, status="done",
                created_at=self.clock.now())
            assistant = ChatMessage(
                session_id=session_id, user_id=actor.user_id, role="assistant",
                content="", client_message_id=f"{client_message_id}:reply",
                status="pending", created_at=self.clock.now())
            session.add_all([user_message, assistant])
            chat_session.last_message_at = self.clock.now()
            if not chat_session.title:
                chat_session.title = content[:40]
            await session.flush()

            jobs = JobService(self.db, self.cfg, self.clock)
            # 与消息同一事务入队：worker 不会在提交前消费，外层回滚不留孤儿任务
            job = await jobs.enqueue(
                session, actor.user_id, "chat_reply",
                {"session_id": str(session_id), "query": content, "history": history,
                 "user_message_id": str(user_message.id),
                 "assistant_message_id": str(assistant.id)},
                f"chat-{client_message_id}",
            )
            assistant.job_id = job.id
            await session.flush()
            return {"user_message": public_message(user_message),
                    "assistant_message_id": str(assistant.id),
                    "job_id": str(job.id), "idempotent": False}

    async def get_message(self, actor: Actor, message_id: UUID) -> dict:
        async with self.db.session() as session:
            row = await session.get(ChatMessage, message_id)
            if row is None or (row.user_id != actor.user_id and not actor.is_admin):
                raise DomainError(404, "message_not_found", "消息不存在")
            return public_message(row)

    async def flag_gap(self, actor: Actor, message_id: UUID) -> dict:
        """标记“待补充案例”；不会自动写入知识库，需管理员人工整理。"""
        async with self.db.session() as session:
            row = await session.get(ChatMessage, message_id)
            if row is None or row.user_id != actor.user_id:
                raise DomainError(404, "message_not_found", "消息不存在")
            row.gap_flagged = True
            await session.flush()
            return public_message(row)

    async def admin_gaps(self, actor: Actor) -> dict:
        require_admin(actor)
        async with self.db.session() as session:
            from app.auth.models import User
            rows = list(await session.scalars(
                select(ChatMessage).where(ChatMessage.gap_flagged.is_(True))
                .order_by(ChatMessage.created_at.desc()).limit(200)))
            items = []
            for row in rows:
                user = await session.get(User, row.user_id)
                items.append({**public_message(row),
                              "username": user.username if user else ""})
            return {"items": items}
