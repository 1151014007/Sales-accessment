"""所有 ORM 模型的注册入口；API、脚本与 worker 通过它保证 FK 目标一致。"""
from app.auth.models import Session, User  # noqa: F401
from app.chat.models import ChatMessage, ChatSession  # noqa: F401
from app.exams.models import (ExamAnswer, ExamApplication, ExamDecision,  # noqa: F401
                              ExamPaper, ExamQuestion, HumanGrade, ObjectiveResult)
from app.jobs.models import AICall, AIJob, AuditEvent  # noqa: F401
from app.knowledge.models import ImportBatch, KnowledgeItem  # noqa: F401
from app.learning.models import (LearningEnrollment, PracticeAttempt,  # noqa: F401
                                 QuestionProgress)
from app.questions.models import BankMember, BankVersion, QuestionRevision  # noqa: F401

__all__ = ["User", "Session", "ImportBatch", "KnowledgeItem",
           "QuestionRevision", "BankVersion", "BankMember",
           "AIJob", "AICall", "AuditEvent",
           "LearningEnrollment", "QuestionProgress", "PracticeAttempt",
           "ExamApplication", "ExamPaper", "ExamQuestion", "ExamAnswer",
           "ObjectiveResult", "HumanGrade", "ExamDecision",
           "ChatSession", "ChatMessage"]
