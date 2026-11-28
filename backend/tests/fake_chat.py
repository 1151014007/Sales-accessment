"""测试替身：离线聊天 Provider（不联网），与 AliyunChat 同接口。"""
from app.providers.chat import ProviderError


class FakeChat:
    """按队列返回预置 JSON 字符串；可注入失败。"""

    provider = "fake"

    def __init__(self, payloads: list[str] | None = None, fail: ProviderError | None = None):
        self.payloads = list(payloads or [])
        self.fail = fail
        self.calls = 0
        self.last_messages = None
        self.last_request_key = None

    async def complete(self, messages, request_key: str) -> dict:
        self.calls += 1
        self.last_messages = messages
        self.last_request_key = request_key
        if self.fail is not None:
            raise self.fail
        content = self.payloads.pop(0) if self.payloads else "{}"
        return {
            "choices": [{"message": {"content": content}}],
            "usage": {"total_tokens": 120, "prompt_tokens": 80, "completion_tokens": 40},
        }
