"""测试替身：确定性 1024 维向量，用于真实 pgvector 检索测试（离线，不联网）。"""
import hashlib
import math


def deterministic_vector(text: str, dim: int = 1024) -> list[float]:
    """按字符 n-gram 哈希生成确定性单位向量；共享文字越多方向越接近。"""
    vec = [0.0] * dim
    cleaned = "".join(ch for ch in text if not ch.isspace())
    for width in (1, 2):
        for i in range(len(cleaned) - width + 1):
            gram = cleaned[i:i + width]
            h = int(hashlib.sha256(gram.encode()).hexdigest()[:8], 16)
            vec[h % dim] += 1.0 / width
    norm = math.sqrt(sum(v * v for v in vec))
    if norm == 0:
        raise ValueError("empty text cannot be embedded")
    return [v / norm for v in vec]


class FakeEmbedder:
    """与 SiliconFlowEmbedder 同接口的离线替身。"""

    provider = "fake"
    model = "fake-bge-test"
    dimension = 1024

    def __init__(self, fail_on: set[str] | None = None):
        self.fail_on = fail_on or set()
        self.calls = 0

    async def embed(self, texts: list[str]) -> list[list[float]]:
        self.calls += 1
        for t in texts:
            if any(marker in t for marker in self.fail_on):
                raise RuntimeError("simulated provider failure")
        return [deterministic_vector(t) for t in texts]
