"""跨包共享的契约类型；业务包之间不循环导入。"""
from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID


class DomainError(Exception):
    """业务错误：status 为 HTTP 状态码，code 为稳定错误码，message 面向用户（脱敏）。

    details 可携带结构化补充信息（如资格 reasons），会合并进统一错误体。
    """

    def __init__(self, status: int, code: str, message: str, details: dict | None = None):
        self.status, self.code, self.message = status, code, message
        self.details = details or {}
        super().__init__(message)


@dataclass(frozen=True)
class Actor:
    """来自会话的当前操作者；用户 ID 永远不接受请求体指定。"""

    user_id: UUID
    role: str

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"


def require_admin(actor: Actor) -> Actor:
    if not actor.is_admin:
        raise DomainError(403, "admin_required", "该操作需要管理员权限")
    return actor


@dataclass(frozen=True)
class Evidence:
    """检索到的内部依据；引用必须能追溯到具体资料与版本。"""

    id: str
    text: str
    source_label: str
    source_locator: str
    version: int
    question: str = ""
    answer: str = ""
    category: str = ""
    score: float | None = None


@dataclass(frozen=True)
class WebEvidence:
    """联网搜索证据；发布日期未知时留空，不猜测。"""

    title: str
    url: str
    snippet: str
    retrieved_at: datetime
    published_at: datetime | None = None


@dataclass(frozen=True)
class SearchOutcome:
    mode: str  # vector / keyword
    evidence: list[Evidence] = field(default_factory=list)

