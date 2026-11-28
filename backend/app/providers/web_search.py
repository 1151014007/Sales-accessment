"""Tavily 联网搜索适配器（官方 HTTP 协议，2026-11-28 核对）。

POST {TAVILY_BASE_URL}/search，Bearer Key，body 固定：
query / search_depth="basic" / max_results / include_answer=false / include_raw_content=false。
每聊天轮最多一次搜索、最多3条来源；不抓取结果 URL；不采用服务商生成的 answer。
无自动重试：超时/网络错误属于不确定结果，由任务账本记录。
"""
from datetime import datetime, timezone

import httpx

from app.contracts import WebEvidence


class WebSearchError(Exception):
    def __init__(self, code: str, message: str, uncertain: bool = False):
        self.code, self.uncertain = code, uncertain
        super().__init__(message)


class TavilySearch:
    provider = "tavily"

    def __init__(self, cfg, transport=None):
        self.cfg = cfg
        self.http = httpx.AsyncClient(
            transport=transport,
            timeout=httpx.Timeout(cfg.llm_timeout_seconds, connect=10),
            trust_env=False,
            headers={"Authorization": "Bearer " + cfg.tavily_api_key.get_secret_value()},
        )

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        await self.http.aclose()

    async def search(self, query: str, max_results: int = 3) -> list[WebEvidence]:
        query = " ".join((query or "").split())[:200]
        if not query:
            return []
        max_results = max(1, min(max_results, 3))
        try:
            response = await self.http.post(
                self.cfg.tavily_base_url.rstrip("/") + "/search",
                json={
                    "query": query,
                    "search_depth": "basic",
                    "max_results": max_results,
                    "include_answer": False,
                    "include_raw_content": False,
                },
            )
        except httpx.HTTPError:
            # 超时/断连：结果未知（可能已计费），交由账本核对，不自动重试
            raise WebSearchError("search_result_unknown", "联网搜索中断，结果需要核对",
                                 uncertain=True) from None
        if response.status_code >= 400:
            raise WebSearchError(
                "search_http_" + str(response.status_code),
                "联网搜索服务拒绝请求",
                uncertain=response.status_code >= 500,
            )
        try:
            payload = response.json()
        except ValueError:
            raise WebSearchError("search_bad_response", "联网搜索响应无法解析",
                                 uncertain=True) from None
        results = payload.get("results") or []
        retrieved_at = datetime.now(timezone.utc)
        evidence: list[WebEvidence] = []
        for item in results[:max_results]:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()
            url = str(item.get("url") or "").strip()
            if not url:
                continue
            published = item.get("published_date")
            published_at = None
            if published:
                try:
                    published_at = datetime.fromisoformat(str(published).replace("Z", "+00:00"))
                except ValueError:
                    published_at = None  # 发布日期未知就留空
            evidence.append(WebEvidence(
                title=title or url, url=url,
                snippet=str(item.get("content") or "").strip()[:800],
                retrieved_at=retrieved_at, published_at=published_at))
        return evidence
