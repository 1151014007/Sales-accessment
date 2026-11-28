"""跨包共享的契约类型；业务包之间不循环导入。"""
from dataclasses import dataclass
from uuid import UUID


class DomainError(Exception):
    """业务错误：status 为 HTTP 状态码，code 为稳定错误码，message 面向用户（脱敏）。"""

    def __init__(self, status: int, code: str, message: str):
        self.status, self.code, self.message = status, code, message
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
