"""所有 ORM 模型的注册入口；API、脚本与 worker 通过它保证 FK 目标一致。"""
from app.auth.models import Session, User  # noqa: F401

__all__ = ["User", "Session"]
