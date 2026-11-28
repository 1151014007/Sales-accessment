"""阿里云 Token Plan 兼容模式聊天适配器。

已验证路线：POST {DASHSCOPE_BASE_URL}/chat/completions，Bearer Key。
付费请求绝不自动重试：网络异常/5xx/超时一律视为“结果未知”向上抛出，
由任务层记账为 unknown，等待人工核对。
"""
import json

import httpx


class ProviderError(Exception):
    def __init__(self, code: str, message: str, uncertain: bool = True):
        self.code, self.uncertain = code, uncertain
        super().__init__(message)


class AliyunChat:
    provider = "aliyun-token-plan"

    def __init__(self, cfg, transport=None):
        self.cfg = cfg
        self.model = cfg.answer_model
        self.http = httpx.AsyncClient(
            transport=transport,
            timeout=httpx.Timeout(cfg.llm_timeout_seconds, connect=15),
            trust_env=False,
            headers={"Authorization": "Bearer " + cfg.dashscope_api_key.get_secret_value()},
        )

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        await self.http.aclose()

    async def complete(self, messages: list[dict], request_key: str,
                       max_tokens: int = 4000, temperature: float = 0.3) -> dict:
        body = {
            "model": self.model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "stream": False,
            "enable_thinking": False,
            "response_format": {"type": "json_object"},
        }
        try:
            response = await self.http.post(
                self.cfg.dashscope_base_url.rstrip("/") + "/chat/completions",
                json=body, headers={"Idempotency-Key": request_key},
            )
        except httpx.HTTPError:
            # 连接失败/超时：可能已扣费，结果未知
            raise ProviderError("provider_result_unknown", "模型请求中断，结果需要核对") from None
        if response.status_code >= 400:
            messages_map = {401: "模型密钥无效", 403: "模型权限不足", 429: "模型服务限流或额度不足"}
            raise ProviderError(
                "provider_http_" + str(response.status_code),
                messages_map.get(response.status_code, "模型服务拒绝或未完成请求"),
                uncertain=response.status_code >= 500,
            )
        try:
            data = response.json()
        except ValueError:
            raise ProviderError("provider_result_unknown", "模型响应无法解析，结果需要核对") from None
        if not isinstance(data, dict) or "choices" not in data:
            raise ProviderError("provider_response_error", "模型未返回正常结构", uncertain=False)
        return data

    @staticmethod
    def document(response: dict) -> dict:
        """提取并解析 JSON 文档；失败是确定性错误（响应已持久化，可本地重处理）。"""
        try:
            content = response["choices"][0]["message"]["content"]
            value = json.loads(content)
            if not isinstance(value, dict):
                raise ValueError("not an object")
            return value
        except (ValueError, KeyError, TypeError, IndexError):
            raise ProviderError("invalid_output", "模型没有返回要求的结构化内容", uncertain=False) from None
