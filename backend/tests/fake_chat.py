"""测试替身：离线聊天 Provider 与搜索 Provider（不联网），与真实适配器同接口。"""
from datetime import datetime, timezone

from app.contracts import WebEvidence
from app.providers.chat import ProviderError


class FakeChat:
    """按队列返回预置 JSON 字符串（可为 callable(messages)->str）；可注入失败。"""

    provider = "fake"

    def __init__(self, payloads=None, fail: ProviderError | None = None):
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
        item = self.payloads.pop(0) if self.payloads else "{}"
        content = item(messages) if callable(item) else item
        return {
            "choices": [{"message": {"content": content}}],
            "usage": {"total_tokens": 120, "prompt_tokens": 80, "completion_tokens": 40},
        }


class FakeSearch:
    """离线联网搜索替身：记录查询，返回预置结果或失败。"""

    provider = "fake-search"

    def __init__(self, results: list[dict] | None = None, fail: Exception | None = None):
        self.results = results if results is not None else [
            {"title": "行业通用退换货惯例", "url": "https://example.com/return-policy",
             "content": "多数电商平台支持七天无理由退货，运费责任视情况而定。"},
        ]
        self.fail = fail
        self.calls = 0
        self.last_query = None

    async def search(self, query: str, max_results: int = 3) -> list[WebEvidence]:
        self.calls += 1
        self.last_query = query
        if self.fail is not None:
            raise self.fail
        now = datetime.now(timezone.utc)
        return [
            WebEvidence(title=r["title"], url=r["url"], snippet=r.get("content", ""),
                        retrieved_at=now, published_at=None)
            for r in self.results[:max_results]
        ]

