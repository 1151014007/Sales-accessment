"""文本向量适配器：硅基流动 BAAI/bge-m3（1024 维）。

真实调用永远经由任务账本（T03）派发；此处只做协议与校验，
不做任何自动重试——超时/断开属于未知结果，由上层记账处理。
"""
import math

import httpx


def validate_embedding(vec: list[float], dimension: int) -> None:
    """校验维度、有限数值与非零向量；不满足即拒绝入库。"""
    if not isinstance(vec, list) or len(vec) != dimension:
        raise ValueError(f"embedding dimension must be {dimension}")
    norm_sq = 0.0
    for value in vec:
        if not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError("embedding contains non-finite value")
        norm_sq += value * value
    if norm_sq <= 0:
        raise ValueError("embedding must not be a zero vector")


class SiliconFlowEmbedder:
    """硅基流动 OpenAI 兼容 /embeddings 接口。"""

    provider = "siliconflow"

    def __init__(self, cfg, transport=None):
        self.cfg = cfg
        self.model = cfg.text_embedding_model
        self.dimension = cfg.text_embedding_dimension
        self.http = httpx.AsyncClient(
            transport=transport,
            timeout=httpx.Timeout(cfg.llm_timeout_seconds, connect=10),
            trust_env=False,
            headers={"Authorization": "Bearer " + cfg.text_embedding_api_key.get_secret_value()},
        )

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        await self.http.aclose()

    async def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        if len(texts) > 32:
            raise ValueError("embedding batch too large")
        # 无自动重试：一次 POST，失败向上抛出由任务层记为未知。
        response = await self.http.post(
            self.cfg.text_embedding_base_url.rstrip("/") + "/embeddings",
            json={"model": self.model, "input": texts, "encoding_format": "float"},
        )
        if response.status_code >= 400:
            raise RuntimeError(f"embedding provider returned {response.status_code}")
        payload = response.json()
        data = payload.get("data") or []
        if len(data) != len(texts):
            raise RuntimeError("embedding provider returned wrong count")
        ordered = sorted(data, key=lambda d: d.get("index", 0))
        vectors = [d["embedding"] for d in ordered]
        for vec in vectors:
            validate_embedding(vec, self.dimension)
        return vectors
