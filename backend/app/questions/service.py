"""题库服务：草稿、校验、发布冻结与学员浏览。"""
from uuid import UUID

from sqlalchemy import func, select

from app.contracts import Actor, DomainError, require_admin
from app.core.clock import Clock
from app.core.db import Database
from app.jobs.service import AuditEvent
from app.knowledge.models import KnowledgeItem
from app.questions.models import BankMember, BankVersion, QuestionRevision

OPTION_KEYS = ("A", "B", "C", "D")


def public_question(row: QuestionRevision, *, with_answer: bool = True) -> dict:
    data = {
        "id": str(row.id),
        "type": row.type,
        "stem": row.stem,
        "options": row.options,
        "category": row.category,
        "difficulty": row.difficulty,
        "status": row.status,
        "version": row.version,
        "source_refs": row.source_refs or [],
    }
    if with_answer:
        data["correct_option"] = row.correct_option
        data["explanation"] = row.explanation
    return data


def public_bank(row: BankVersion) -> dict:
    return {
        "id": str(row.id),
        "number": row.number,
        "name": row.name,
        "status": row.status,
        "question_count": row.question_count,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "published_at": row.published_at.isoformat() if row.published_at else None,
    }


async def validate_question_payload(session, data: dict) -> dict:
    """校验单选题结构；任何一项不满足即 422 拒绝。返回规范化载荷。"""
    stem = (data.get("stem") or "").strip()
    if len(stem) < 5:
        raise DomainError(422, "invalid_question", "题干不能为空且至少5个字符")
    options = data.get("options")
    if not isinstance(options, dict) or set(options.keys()) != set(OPTION_KEYS):
        raise DomainError(422, "invalid_question", "单选题必须恰好有 A/B/C/D 四个选项")
    cleaned = {}
    for key in OPTION_KEYS:
        value = str(options.get(key) or "").strip()
        if not value:
            raise DomainError(422, "invalid_question", f"选项 {key} 不能为空")
        cleaned[key] = value
    if len(set(cleaned.values())) != 4:
        raise DomainError(422, "invalid_question", "四个选项内容必须互不相同")
    correct = (data.get("correct_option") or "").strip().upper()
    if correct not in OPTION_KEYS:
        raise DomainError(422, "invalid_question", "正确答案必须是 A/B/C/D 之一")
    explanation = (data.get("explanation") or "").strip()
    if not explanation:
        raise DomainError(422, "invalid_question", "必须提供解析")
    source_refs = data.get("source_refs")
    if not isinstance(source_refs, list) or not source_refs:
        raise DomainError(422, "invalid_question", "必须绑定至少一条资料来源")
    normalized_refs = []
    for ref in source_refs[:8]:
        item_id = ref.get("item_id") if isinstance(ref, dict) else None
        try:
            parsed = UUID(str(item_id))
        except (ValueError, TypeError):
            raise DomainError(422, "invalid_question", "来源引用格式不正确") from None
        item = await session.get(KnowledgeItem, parsed)
        if item is None:
            raise DomainError(422, "invalid_question", "来源引用指向不存在的资料")
        normalized_refs.append({
            "item_id": str(item.id),
            "source_locator": item.source_locator,
            "question": item.question,
            "answer": item.answer,
            "version": item.version,
        })
    category = str(data.get("category") or "").strip()[:80]
    difficulty = str(data.get("difficulty") or "medium").strip()
    if difficulty not in {"easy", "medium", "hard"}:
        difficulty = "medium"
    return {
        "stem": stem, "options": cleaned, "correct_option": correct,
        "explanation": explanation, "source_refs": normalized_refs,
        "category": category, "difficulty": difficulty,
    }


class QuestionService:
    def __init__(self, db: Database, cfg, clock: Clock):
        self.db, self.cfg, self.clock = db, cfg, clock

    # --- 管理：题库 ---------------------------------------------------------

    async def create_bank(self, actor: Actor, name: str) -> dict:
        require_admin(actor)
        name = (name or "").strip()
        if not 1 <= len(name) <= 120:
            raise DomainError(422, "invalid_name", "题库名称必填且不超过120字")
        async with self.db.session() as session:
            max_number = await session.scalar(select(func.max(BankVersion.number))) or 0
            bank = BankVersion(number=max_number + 1, name=name, status="draft",
                               created_by=actor.user_id)
            session.add(bank)
            await session.flush()
            return public_bank(bank)

    async def list_banks(self, actor: Actor) -> dict:
        require_admin(actor)
        async with self.db.session() as session:
            rows = list(await session.scalars(
                select(BankVersion).order_by(BankVersion.number.desc()).limit(100)))
            return {"items": [public_bank(r) for r in rows]}

    async def _bank_with_questions(self, session, bank_id: UUID):
        bank = await session.get(BankVersion, bank_id)
        if bank is None:
            raise DomainError(404, "bank_not_found", "题库不存在")
        rows = await session.execute(
            select(QuestionRevision, BankMember.position)
            .join(BankMember, BankMember.question_revision_id == QuestionRevision.id)
            .where(BankMember.bank_id == bank.id)
            .order_by(BankMember.position))
        return bank, [(q, pos) for q, pos in rows.all()]

    async def get_bank(self, actor: Actor, bank_id: UUID) -> dict:
        require_admin(actor)
        async with self.db.session() as session:
            bank, members = await self._bank_with_questions(session, bank_id)
            return {**public_bank(bank),
                    "questions": [public_question(q) for q, _ in members]}

    async def add_question(self, actor: Actor, bank_id: UUID, data: dict) -> dict:
        require_admin(actor)
        async with self.db.session() as session:
            bank = await session.scalar(
                select(BankVersion).where(BankVersion.id == bank_id).with_for_update())
            if bank is None:
                raise DomainError(404, "bank_not_found", "题库不存在")
            if bank.status != "draft":
                raise DomainError(409, "bank_frozen", "已发布题库不可再增删题目")
            payload = await validate_question_payload(session, data)
            question = QuestionRevision(status="draft", created_by=actor.user_id, **payload)
            session.add(question)
            await session.flush()
            session.add(BankMember(bank_id=bank.id, question_revision_id=question.id,
                                   position=bank.question_count + 1))
            bank.question_count += 1
            await session.flush()
            return public_question(question)

    async def patch_question(self, actor: Actor, question_id: UUID, patch: dict) -> dict:
        require_admin(actor)
        expected = patch.get("expected_version")
        if not isinstance(expected, int):
            raise DomainError(422, "version_required", "需要 expected_version 乐观锁")
        async with self.db.session() as session:
            row = await session.scalar(
                select(QuestionRevision).where(QuestionRevision.id == question_id)
                .with_for_update())
            if row is None:
                raise DomainError(404, "question_not_found", "题目不存在")
            if row.status != "draft":
                raise DomainError(409, "question_frozen", "已发布题目不可原地修改")
            if row.created_by != actor.user_id:
                raise DomainError(409, "not_owner", "不能编辑他人创建的草稿")
            if row.version != expected:
                raise DomainError(409, "version_conflict", "题目已被更新，请刷新后重试")
            merged = {
                "stem": patch.get("stem", row.stem),
                "options": patch.get("options", row.options),
                "correct_option": patch.get("correct_option", row.correct_option),
                "explanation": patch.get("explanation", row.explanation),
                "source_refs": patch.get("source_refs", row.source_refs),
                "category": patch.get("category", row.category),
                "difficulty": patch.get("difficulty", row.difficulty),
            }
            payload = await validate_question_payload(session, merged)
            for key, value in payload.items():
                setattr(row, key, value)
            row.version += 1
            await session.flush()
            await session.refresh(row)
            return public_question(row)

    async def delete_question(self, actor: Actor, question_id: UUID) -> dict:
        require_admin(actor)
        async with self.db.session() as session:
            row = await session.get(QuestionRevision, question_id)
            if row is None:
                raise DomainError(404, "question_not_found", "题目不存在")
            if row.status != "draft":
                raise DomainError(409, "question_frozen", "已发布题目不可删除")
            if row.created_by != actor.user_id:
                raise DomainError(409, "not_owner", "不能删除他人创建的草稿")
            member = await session.scalar(select(BankMember)
                                          .where(BankMember.question_revision_id == row.id))
            if member is not None:
                bank = await session.get(BankVersion, member.bank_id)
                if bank.status != "draft":
                    raise DomainError(409, "bank_frozen", "已发布题库不可再增删题目")
                await session.delete(member)
                bank.question_count = max(0, bank.question_count - 1)
            await session.delete(row)
            return {"deleted": str(question_id)}

    async def publish(self, actor: Actor, bank_id: UUID) -> dict:
        require_admin(actor)
        async with self.db.session() as session:
            bank = await session.scalar(
                select(BankVersion).where(BankVersion.id == bank_id).with_for_update())
            if bank is None:
                raise DomainError(404, "bank_not_found", "题库不存在")
            if bank.status == "published":
                return public_bank(bank)  # 幂等
            if bank.status != "draft":
                raise DomainError(409, "bank_not_draft", "只有草稿题库可以发布")
            bank, members = await self._bank_with_questions(session, bank_id)
            if not members:
                raise DomainError(409, "empty_bank", "空题库不能发布")
            for question, _ in members:
                await validate_question_payload(session, {
                    "stem": question.stem, "options": question.options,
                    "correct_option": question.correct_option, "explanation": question.explanation,
                    "source_refs": question.source_refs, "category": question.category,
                    "difficulty": question.difficulty,
                })
            for question, _ in members:
                question.status = "published"
            bank.status = "published"
            bank.published_at = self.clock.now()
            session.add(AuditEvent(actor_id=actor.user_id, action="bank_published",
                                   entity_type="bank_version", entity_id=bank.id,
                                   data={"number": bank.number,
                                         "question_count": bank.question_count}))
            await session.flush()
            return public_bank(bank)

    async def retire(self, actor: Actor, bank_id: UUID) -> dict:
        require_admin(actor)
        async with self.db.session() as session:
            bank = await session.scalar(
                select(BankVersion).where(BankVersion.id == bank_id).with_for_update())
            if bank is None:
                raise DomainError(404, "bank_not_found", "题库不存在")
            if bank.status == "retired":
                return public_bank(bank)
            if bank.status != "published":
                raise DomainError(409, "bank_not_published", "只有已发布题库可以停用")
            bank.status = "retired"
            session.add(AuditEvent(actor_id=actor.user_id, action="bank_retired",
                                   entity_type="bank_version", entity_id=bank.id,
                                   data={"number": bank.number}))
            await session.flush()
            return public_bank(bank)

    # --- 学员浏览（自由，无申请） -------------------------------------------

    async def learner_banks(self, actor: Actor) -> dict:
        async with self.db.session() as session:
            rows = list(await session.scalars(
                select(BankVersion).where(BankVersion.status == "published")
                .order_by(BankVersion.number.desc())))
            return {"items": [public_bank(r) for r in rows]}

    async def learner_questions(self, actor: Actor, bank_id: UUID, page: int = 1,
                                page_size: int = 20, keyword: str | None = None,
                                category: str | None = None) -> dict:
        page = max(1, page)
        page_size = min(100, max(1, page_size))
        async with self.db.session() as session:
            bank = await session.get(BankVersion, bank_id)
            if bank is None or bank.status != "published":
                # 草稿/停用题库对学员隐藏
                raise DomainError(404, "bank_not_found", "题库不存在")
            stmt = (select(QuestionRevision)
                    .join(BankMember, BankMember.question_revision_id == QuestionRevision.id)
                    .where(BankMember.bank_id == bank.id))
            if keyword:
                stmt = stmt.where(QuestionRevision.stem.ilike(f"%{keyword.strip()}%"))
            if category:
                stmt = stmt.where(QuestionRevision.category == category.strip())
            total = await session.scalar(select(func.count()).select_from(stmt.subquery()))
            rows = list(await session.scalars(
                stmt.order_by(BankMember.position)
                .offset((page - 1) * page_size).limit(page_size)))
            return {"items": [public_question(r) for r in rows], "total": total,
                    "page": page, "page_size": page_size, "bank": public_bank(bank)}

    # --- AI 草稿入库（worker 调用） -----------------------------------------

    async def import_generated(self, session, bank: BankVersion, evidence: list[dict],
                               questions: list[dict], created_by: UUID) -> tuple[int, int]:
        """把通过校验的模型草稿挂到题库；返回 (created, skipped)。"""
        evidence_ids = {e["item_id"] for e in evidence}
        locator_by_id = {e["item_id"]: e for e in evidence}
        created = skipped = 0
        for raw in questions:
            if not isinstance(raw, dict):
                skipped += 1
                continue
            refs = raw.get("source_refs") or []
            ref_ids = [str(r.get("item_id")) for r in refs if isinstance(r, dict)]
            if not ref_ids or not set(ref_ids) <= evidence_ids:
                skipped += 1  # 引用必须来自本轮真实证据
                continue
            options = raw.get("options")
            if not isinstance(options, dict) or set(options.keys()) != set(OPTION_KEYS):
                skipped += 1
                continue
            values = [str(v or "").strip() for v in options.values()]
            correct = str(raw.get("correct_option") or "").strip().upper()
            stem = str(raw.get("stem") or "").strip()
            explanation = str(raw.get("explanation") or "").strip()
            if (len(values) != 4 or any(not v for v in values) or len(set(values)) != 4
                    or correct not in OPTION_KEYS or len(stem) < 5 or not explanation):
                skipped += 1
                continue
            normalized_refs = []
            for ref_id in ref_ids[:8]:
                source = locator_by_id[ref_id]
                normalized_refs.append({
                    "item_id": ref_id,
                    "source_locator": source.get("source_locator", ""),
                    "question": source.get("question", ""),
                    "answer": source.get("answer", ""),
                    "version": source.get("version", 1),
                })
            difficulty = str(raw.get("difficulty") or "medium")
            question = QuestionRevision(
                stem=stem, options={k: str(options[k]).strip() for k in OPTION_KEYS},
                correct_option=correct, explanation=explanation,
                source_refs=normalized_refs,
                category=str(raw.get("category") or "").strip()[:80],
                difficulty=difficulty if difficulty in {"easy", "medium", "hard"} else "medium",
                status="draft", created_by=created_by,
            )
            session.add(question)
            await session.flush()
            session.add(BankMember(bank_id=bank.id, question_revision_id=question.id,
                                   position=bank.question_count + created + 1))
            created += 1
        bank.question_count += created
        return created, skipped
