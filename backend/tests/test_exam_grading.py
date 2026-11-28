"""T06：作答CAS、客观判分、人工评分、最终裁决与24h补考的真实行为测试。"""
from datetime import datetime, timedelta
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import select

# exam_env 等 fixture 通过导入注册到本模块（pytest 惯用法）
from tests.test_exam_papers import (approve, apply_exam, evidence_of,  # noqa: F401
                                    exam_env, make_worker, subjective_payload)


async def ready_paper(env) -> str:
    """申请→批准→成功生成4道主观题→发卷；返回 paper_id。"""
    application = (await apply_exam(env)).json()
    paper = (await approve(env, application["id"])).json()["paper"]
    evidence = await evidence_of(env)
    env.chat.payloads = [subjective_payload(4, evidence)]
    await make_worker(env).run_once()
    publish = await env.admin.post(f"/api/v1/admin/exams/{paper['id']}/publish")
    assert publish.status_code == 200, publish.text
    return paper["id"]


async def learner_view(env, paper_id) -> dict:
    response = await env.learner.get(f"/api/v1/exams/{paper_id}")
    assert response.status_code == 200, response.text
    return response.json()


async def save_answers(env, paper_id, version, answers):
    return await env.learner.put(f"/api/v1/exams/{paper_id}/answers", json={
        "expected_version": version,
        "answers": answers,
    })


# --- 客观分计算（纯函数） ---------------------------------------------------

def test_objective_score_decimal():
    from app.exams.grading import objective_score

    assert objective_score(correct_count=16) == Decimal("60.00")
    assert objective_score(correct_count=8) == Decimal("30.00")
    assert objective_score(correct_count=0) == Decimal("0.00")
    assert objective_score(correct_count=3) == Decimal("11.25")


# --- 作答与草稿 CAS ---------------------------------------------------------

async def test_answer_autosave_cas_and_refresh(exam_env):
    env = exam_env
    paper_id = await ready_paper(env)
    view = await learner_view(env, paper_id)
    version = view["paper"]["paper_version"]
    objective = [q for q in view["questions"] if q["type"] == "single_choice"]

    saved = await save_answers(env, paper_id, version, [
        {"question_id": objective[0]["id"], "answer": "A"},
        {"question_id": objective[1]["id"], "answer": "B"},
    ])
    assert saved.status_code == 200, saved.text
    new_version = saved.json()["paper_version"]
    assert new_version == version + 1

    # 旧版本再写 → 409
    conflict = await save_answers(env, paper_id, version, [
        {"question_id": objective[2]["id"], "answer": "C"}])
    assert conflict.status_code == 409

    # 刷新恢复：返回同一卷与已保存答案
    refreshed = await learner_view(env, paper_id)
    assert refreshed["paper"]["id"] == paper_id
    answers = {a["question_id"]: a for a in refreshed["answers"]}
    assert answers[objective[0]["id"]]["answer"] == "A"
    assert answers[objective[1]["id"]]["answer"] == "B"
    assert refreshed["paper"]["status"] == "answering"


async def test_submit_computes_objective_and_idempotent(exam_env):
    env = exam_env
    paper_id = await ready_paper(env)
    view = await learner_view(env, paper_id)
    version = view["paper"]["paper_version"]
    objective = [q for q in view["questions"] if q["type"] == "single_choice"]
    subjective = [q for q in view["questions"] if q["type"] == "subjective"]

    # 16题中答对8题（题库答案全为A）
    answers = []
    for i, q in enumerate(objective):
        answers.append({"question_id": q["id"], "answer": "A" if i < 8 else "B"})
    for q in subjective:
        answers.append({"question_id": q["id"], "text_answer": "我会先核实订单条件，再引用公司案例答复。"})
    saved = await save_answers(env, paper_id, version, answers)
    assert saved.status_code == 200

    submit = await env.learner.post(f"/api/v1/exams/{paper_id}/submit",
                                    json={"idempotency_key": "sub-1", "confirm_unanswered": True})
    assert submit.status_code == 200, submit.text
    result = submit.json()
    assert result["objective"]["correct_count"] == 8
    assert result["objective"]["score"] == "30.00"
    assert result["status"] == "submitted"

    # 重复交卷幂等：同一份分数
    again = await env.learner.post(f"/api/v1/exams/{paper_id}/submit",
                                   json={"idempotency_key": "sub-2", "confirm_unanswered": True})
    assert again.status_code == 200
    assert again.json()["objective"]["score"] == "30.00"

    # 交卷后不能改答案
    frozen = await save_answers(env, paper_id, result["paper_version"],
                                [{"question_id": objective[0]["id"], "answer": "C"}])
    assert frozen.status_code == 409


async def test_unanswered_prompt_then_confirm(exam_env):
    env = exam_env
    paper_id = await ready_paper(env)
    # 不作答直接交卷：先提示未答题
    prompt = await env.learner.post(f"/api/v1/exams/{paper_id}/submit",
                                    json={"idempotency_key": "sub-empty",
                                          "confirm_unanswered": False})
    assert prompt.status_code == 409
    body = prompt.json()
    assert body["code"] == "unanswered_questions"
    assert body["unanswered_count"] == 20
    # 确认后提交：客观空题0分，主观留给管理员
    confirmed = await env.learner.post(f"/api/v1/exams/{paper_id}/submit",
                                       json={"idempotency_key": "sub-empty",
                                             "confirm_unanswered": True})
    assert confirmed.status_code == 200
    assert confirmed.json()["objective"]["correct_count"] == 0
    assert confirmed.json()["objective"]["score"] == "0.00"


# --- 人工评分与裁决 ---------------------------------------------------------

async def submitted_paper(env) -> str:
    paper_id = await ready_paper(env)
    await env.learner.post(f"/api/v1/exams/{paper_id}/submit",
                           json={"idempotency_key": f"s-{uuid4().hex[:6]}",
                                 "confirm_unanswered": True})
    return paper_id


async def admin_detail(env, paper_id) -> dict:
    response = await env.admin.get(f"/api/v1/admin/exams/{paper_id}")
    assert response.status_code == 200
    return response.json()


async def put_grades(env, paper_id, grades):
    return await env.admin.put(f"/api/v1/admin/exams/{paper_id}/grades", json={"grades": grades})


async def test_human_grading_and_decision_flow(exam_env):
    env = exam_env
    paper_id = await submitted_paper(env)
    detail = await admin_detail(env, paper_id)
    subjective = [q for q in detail["questions"] if q["type"] == "subjective"]
    assert len(subjective) == 4

    # 越界分数拒绝
    bad = await put_grades(env, paper_id, [
        {"question_id": q["id"], "score": 11 if i == 0 else 8, "feedback": "达标", "expected_version": 0}
        for i, q in enumerate(subjective)])
    assert bad.status_code == 422

    # 重复题号拒绝
    dup = await put_grades(env, paper_id, [
        {"question_id": subjective[0]["id"], "score": 8, "feedback": "好", "expected_version": 0},
        {"question_id": subjective[0]["id"], "score": 7, "feedback": "重复", "expected_version": 0},
    ])
    assert dup.status_code == 422

    # 缺题不能裁决
    partial = await put_grades(env, paper_id, [
        {"question_id": subjective[0]["id"], "score": 8, "feedback": "引用准确", "expected_version": 0},
        {"question_id": subjective[1]["id"], "score": 7, "feedback": "差异分析到位", "expected_version": 0},
        {"question_id": subjective[2]["id"], "score": 9, "feedback": "待确认事项清晰", "expected_version": 0},
    ])
    assert partial.status_code == 200
    detail2 = await admin_detail(env, paper_id)
    early_decision = await env.admin.post(f"/api/v1/admin/exams/{paper_id}/decision", json={
        "expected_version": detail2["paper"]["paper_version"],
        "verdict": "passed", "reason": "总分很高，直接通过"})
    assert early_decision.status_code == 409
    assert early_decision.json()["code"] == "grading_incomplete"

    # 已有评分的版本冲突
    stale = await put_grades(env, paper_id, [
        {"question_id": subjective[0]["id"], "score": 5, "feedback": "改分", "expected_version": 0}])
    assert stale.status_code == 409

    # 补齐第4题（用正确版本）
    grade0 = next(g for g in detail2["grades"] if g["question_id"] == subjective[0]["id"])
    rest = await put_grades(env, paper_id, [
        {"question_id": subjective[3]["id"], "score": 6, "feedback": "基本合格", "expected_version": 0},
        {"question_id": subjective[0]["id"], "score": 9, "feedback": "复核后上调",
         "expected_version": grade0["version"]},
    ])
    assert rest.status_code == 200

    # learner 不能评分
    learner_grade = await env.learner.put(f"/api/v1/exams/{paper_id}/grades",
                                          json={"grades": []})
    assert learner_grade.status_code in (403, 404, 405)

    # 全部人工分完成后显式裁决（客观0 + 主观 9+7+9+6=31，仍须裁决）
    detail3 = await admin_detail(env, paper_id)
    assert detail3["objective"]["score"] == "0.00"
    assert len(detail3["grades"]) == 4
    decision = await env.admin.post(f"/api/v1/admin/exams/{paper_id}/decision", json={
        "expected_version": detail3["paper"]["paper_version"],
        "verdict": "failed", "reason": "客观题全部未答，基础政策掌握不足；主观回答合格，建议补强原题学习后补考。"})
    assert decision.status_code == 200, decision.text
    body = decision.json()
    assert body["verdict"] == "failed"
    assert body["total_score"] == "31.00"

    # 重复裁决被拒（不可悄悄覆盖）
    again = await env.admin.post(f"/api/v1/admin/exams/{paper_id}/decision", json={
        "expected_version": body["paper_version"], "verdict": "passed", "reason": "试图改判"})
    assert again.status_code == 409

    # 学员看到完整反馈
    result = await learner_view(env, paper_id)
    assert result["paper"]["status"] == "finalized"
    assert result["decision"]["verdict"] == "failed"
    assert result["decision"]["reason"]
    assert result["objective"]["score"] == "0.00"
    graded = [q for q in result["questions"] if q["type"] == "subjective"]
    assert all("grade" in q for q in graded)
    # 裁决后公开正确答案与解析
    objective = [q for q in result["questions"] if q["type"] == "single_choice"]
    assert objective[0]["correct_option"] == "A"


async def test_perfect_objective_not_auto_passed(exam_env):
    env = exam_env
    paper_id = await ready_paper(env)
    view = await learner_view(env, paper_id)
    objective = [q for q in view["questions"] if q["type"] == "single_choice"]
    subjective = [q for q in view["questions"] if q["type"] == "subjective"]
    answers = [{"question_id": q["id"], "answer": "A"} for q in objective]
    answers += [{"question_id": q["id"], "text_answer": "完整回答"} for q in subjective]
    await save_answers(env, paper_id, view["paper"]["paper_version"], answers)
    submit = await env.learner.post(f"/api/v1/exams/{paper_id}/submit",
                                    json={"idempotency_key": "sub-full", "confirm_unanswered": True})
    assert submit.json()["objective"]["score"] == "60.00"
    grades = [{"question_id": q["id"], "score": 10, "feedback": "满分", "expected_version": 0}
              for q in subjective]
    assert (await put_grades(env, paper_id, grades)).status_code == 200
    detail2 = await admin_detail(env, paper_id)
    # 总分100也不会自动通过：未裁决前状态仍是 submitted
    assert detail2["paper"]["status"] == "submitted"
    assert detail2["decision"] is None
    decision = await env.admin.post(f"/api/v1/admin/exams/{paper_id}/decision", json={
        "expected_version": detail2["paper"]["paper_version"],
        "verdict": "passed", "reason": "客观满分，主观全部达标，通过最终认证。"})
    assert decision.status_code == 200
    assert decision.json()["total_score"] == "100.00"


# --- 24h 补考边界 -----------------------------------------------------------

async def test_retake_24h_boundary_from_decision(exam_env):
    env = exam_env
    paper_id = await submitted_paper(env)
    detail = await admin_detail(env, paper_id)
    subjective = [q for q in detail["questions"] if q["type"] == "subjective"]
    await put_grades(env, paper_id, [
        {"question_id": q["id"], "score": 5, "feedback": "待提高", "expected_version": 0}
        for q in subjective])
    detail2 = await admin_detail(env, paper_id)
    decision = await env.admin.post(f"/api/v1/admin/exams/{paper_id}/decision", json={
        "expected_version": detail2["paper"]["paper_version"],
        "verdict": "failed", "reason": "未通过：需要重新学习后再考。"})
    assert decision.status_code == 200
    decided_at = datetime.fromisoformat(decision.json()["decided_at"])

    from app.auth.models import User
    from app.exams.eligibility import EligibilityService

    service = EligibilityService(env.db, env.cfg, env.clock)
    async with env.db.session() as session:
        user = await session.scalar(select(User).where(User.username == "exam-learner"))
        user_id = user.id

    # 计时从管理员 failed 裁决开始，而不是交卷/生成时间
    env.clock.set(decided_at + timedelta(hours=24, seconds=-1))
    early = await service.evaluate(user_id, env.clock.now())
    assert early.can_apply is False
    assert "retake_wait" in early.reasons
    assert early.next_apply_at is not None

    env.clock.set(decided_at + timedelta(hours=24))
    ok = await service.evaluate(user_id, env.clock.now())
    assert ok.can_apply is True

    # 学习进度保留：不需要重刷题库
    assert ok.completed == ok.required

    # 24h 后可再次申请并生成独立新卷（round 2）
    response = await apply_exam(env, key="retake-1")
    assert response.status_code == 201, response.text
    assert response.json()["round"] == 2
    paper2 = (await approve(env, response.json()["id"], key="retake-gen")).json()["paper"]
    assert paper2["id"] != paper_id


async def test_rejected_application_no_24h_wait(exam_env):
    env = exam_env
    application = (await apply_exam(env)).json()
    reject = await env.admin.post(
        f"/api/v1/admin/exam-applications/{application['id']}/reject",
        json={"reason": "资料版本待更新"})
    assert reject.status_code == 200
    # 拒绝不触发补考等待：可以立即申请
    again = await apply_exam(env, key="after-reject")
    assert again.status_code == 201


async def test_passed_not_reopen_by_default(exam_env):
    env = exam_env
    paper_id = await ready_paper(env)
    await env.learner.post(f"/api/v1/exams/{paper_id}/submit",
                           json={"idempotency_key": "sub-pass", "confirm_unanswered": True})
    detail = await admin_detail(env, paper_id)
    subjective = [q for q in detail["questions"] if q["type"] == "subjective"]
    await put_grades(env, paper_id, [
        {"question_id": q["id"], "score": 10, "feedback": "优秀", "expected_version": 0}
        for q in subjective])
    detail2 = await admin_detail(env, paper_id)
    decision = await env.admin.post(f"/api/v1/admin/exams/{paper_id}/decision", json={
        "expected_version": detail2["paper"]["paper_version"],
        "verdict": "passed", "reason": "通过最终认证"})
    assert decision.status_code == 200

    # 通过后不默认开放重复认证
    response = await apply_exam(env, key="again-after-pass")
    assert response.status_code == 409
    assert "already_passed" in response.json()["reasons"]
