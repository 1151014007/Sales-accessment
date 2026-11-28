"""演示/验收种子：训练样例资料 + 24 道手工原题 + 回溯注册时间的演示学员。

明确声明：
- 数据来自 data/sample/服饰导购培训样例.csv，是“训练样例政策”，不是任何公司真实制度。
- 演示学员 registered_at 回溯 9 天属于测试夹具，仅在本脚本创建的演示账号上生效；
  产品接口不接受客户端时间，168h/24h 边界已在独立 _test 库由 pytest 验证。
- 向量使用离线确定性替身（与 e2e_worker 相同），真实向量联调见 smoke_cloud.py。
脚本幂等：重复运行不重复导入、不重复建库、不改已有账号密码。
"""
import asyncio
from datetime import timedelta
import secrets

from sqlalchemy import select

from app.contracts import Actor
from app.core.clock import Clock
from app.core.config import ROOT, get_settings
from app.core.db import Database
from app.core.security import hash_password

SAMPLE_CSV = ROOT / "data" / "sample" / "服饰导购培训样例.csv"
ACCOUNTS_FILE = ROOT / ".local" / "accounts.json"
BANK_NAME = "服饰导购原始题库（训练样例）"
DEMO_LEARNER = "demo-learner"
QUESTION_COUNT = 24


def _load_accounts() -> dict:
    if ACCOUNTS_FILE.exists():
        import json
        return json.loads(ACCOUNTS_FILE.read_text(encoding="utf-8"))
    return {}


def _save_accounts(data: dict):
    import json
    ACCOUNTS_FILE.parent.mkdir(parents=True, exist_ok=True)
    ACCOUNTS_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


async def seed(database_url: str | None = None):
    from app.auth.models import User
    from app.auth.service import bootstrap_admin
    from app.knowledge.models import ImportBatch, KnowledgeItem
    from app.knowledge.service import KnowledgeService
    from app.questions.models import BankVersion
    from app.questions.service import QuestionService
    from scripts.e2e_worker import ScriptedEmbedder

    cfg = get_settings()
    cfg.validate_runtime()
    db = Database(database_url or cfg.database_url)
    clock = Clock()
    accounts = _load_accounts()
    try:
        admin_info = await bootstrap_admin(db, cfg)
        accounts.setdefault("admin", {"username": admin_info["username"],
                                      "password_location": ".env BOOTSTRAP_ADMIN_PASSWORD"})
        async with db.session() as session:
            admin = await session.scalar(select(User).where(User.username == admin_info["username"]))
            admin_actor = Actor(admin.id, "admin")

        # 1) 导入训练样例资料（file_hash 幂等）
        knowledge = KnowledgeService(db, cfg, clock, embedder=ScriptedEmbedder())
        data = SAMPLE_CSV.read_bytes()
        batch_public = await knowledge.preview(admin_actor, SAMPLE_CSV.name, data)
        if batch_public["status"] == "preview":
            committed = await knowledge.commit(admin_actor, __import__("uuid").UUID(batch_public["id"]))
            print(f"导入资料 {committed['item_count']} 条（批次 {batch_public['id'][:8]}）")
        else:
            print("资料批次已存在，跳过导入")
        async with db.session() as session:
            batch = await session.scalar(select(ImportBatch).where(
                ImportBatch.file_hash == batch_public["file_hash"]))
            from app.knowledge.models import KnowledgeItem as KI
            items = list(await session.scalars(select(KI).where(KI.batch_id == batch.id)))
            pending = [i for i in items if i.embedding_status == "pending"]
            if pending:
                done = await knowledge.embed_items(session, pending)
                print(f"离线向量索引 {done} 条（演示用确定性替身向量）")
            del items, batch

        # 2) 手工建 24 道原题并发布（离线可完成全流程）
        questions = QuestionService(db, cfg, clock)
        async with db.session() as session:
            existing_bank = await session.scalar(select(BankVersion).where(BankVersion.name == BANK_NAME))
        if existing_bank is not None:
            print(f"题库《{BANK_NAME}》已存在（status={existing_bank.status}），跳过")
        else:
            async with db.session() as session:
                items = list(await session.scalars(
                    select(KnowledgeItem).where(KnowledgeItem.status == "active")
                    .order_by(KnowledgeItem.row_number).limit(QUESTION_COUNT)))
            bank = await questions.create_bank(admin_actor, BANK_NAME)
            from uuid import UUID
            for item in items:
                await questions.add_question(admin_actor, UUID(bank["id"]), {
                    "stem": f"关于「{item.question}」，下列哪项符合训练样例口径？",
                    "options": {
                        "A": item.answer[:60],
                        "B": "无需核实，直接按顾客要求办理",
                        "C": "一律拒绝，让顾客自行联系平台",
                        "D": "先承诺额外补偿再上报主管",
                    },
                    "correct_option": "A",
                    "explanation": f"依据训练样例 {item.source_locator}：{item.answer[:80]}",
                    "source_refs": [{"item_id": str(item.id)}],
                    "category": item.category,
                    "difficulty": "medium",
                })
            published = await questions.publish(admin_actor, UUID(bank["id"]))
            print(f"题库已发布：{published['question_count']} 题")

        # 3) 演示学员：注册满 9 天（测试夹具，非产品接口能力）
        db_name = (database_url or cfg.database_url).rsplit("/", 1)[-1]
        async with db.session() as session:
            learner = await session.scalar(select(User).where(User.username == DEMO_LEARNER))
            if learner is None:
                import os

                password = os.environ.get("SEED_DEMO_LEARNER_PASSWORD") or secrets.token_urlsafe(12)
                learner = User(username=DEMO_LEARNER, password_hash=hash_password(password),
                               display_name="演示学员（训练样例）", role="learner",
                               registered_at=clock.now() - timedelta(days=9))
                session.add(learner)
                entry = {"username": DEMO_LEARNER, "password": password,
                         "note": "演示账号；registered_at 为种子回溯9天的测试夹具"}
                accounts.setdefault("databases", {}).setdefault(db_name, {})["demo_learner"] = entry
                accounts["demo_learner"] = entry
                _save_accounts(accounts)
                print(f"演示学员 {DEMO_LEARNER} 已创建（库 {db_name}）；密码写入 {ACCOUNTS_FILE}")
            else:
                # 演示库维护：显式提供 SEED_DEMO_LEARNER_PASSWORD 时可重置演示学员密码
                import os

                reset_pw = os.environ.get("SEED_DEMO_LEARNER_PASSWORD")
                if reset_pw:
                    learner.password_hash = hash_password(reset_pw)
                    entry = {"username": DEMO_LEARNER, "password": reset_pw,
                             "note": "演示账号；registered_at 为种子回溯9天的测试夹具"}
                    accounts.setdefault("databases", {}).setdefault(db_name, {})["demo_learner"] = entry
                    accounts["demo_learner"] = entry
                    _save_accounts(accounts)
                    print(f"演示学员 {DEMO_LEARNER} 密码已重置（库 {db_name}）")
                else:
                    print(f"演示学员 {DEMO_LEARNER} 已存在（库 {db_name}），保持不变")
        print("种子完成。账号信息（不含管理员密码）在 .local/accounts.json")
    finally:
        await db.close()


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="演示/验收数据种子（幂等）")
    parser.add_argument("--database-url", default=None)
    args = parser.parse_args()
    asyncio.run(seed(args.database_url))
