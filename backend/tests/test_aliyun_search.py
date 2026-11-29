"""阿里云 Responses 联网：离线协议、来源证明、用量和配置隔离。"""
import json

import httpx
import pytest

from app.core.config import Settings
from app.jobs.service import JobService
from app.providers import web_search


def config(**kwargs):
    return Settings(_env_file=None, DASHSCOPE_API_KEY="test-aliyun-key",
                    WEB_SEARCH_ENABLED=True, WEB_SEARCH_PROVIDER="aliyun",
                    WEB_SEARCH_MODEL="qwen3.8-flash", **kwargs)


def response_payload():
    return {
        "id": "response-test", "status": "completed", "model": "qwen3.8-flash",
        "usage": {"input_tokens": 100, "output_tokens": 50, "total_tokens": 150},
        "tool_usage": {"web_search": {"count": 1}},
        "output": [
            {"type": "web_search_call", "status": "completed", "action": {
                "type": "search", "sources": [
                    {"type": "url", "url": "https://example.org/policy", "title": "规则原文",
                     "snippet": "仅供参考的检索片段"},
                    {"type": "url", "url": "https://example.org/other"},
                ]}},
            {"type": "message", "content": [{"type": "output_text",
                "text": "模型生成的解释 https://invented.example/fake",
                "annotations": [{"type": "url_citation", "url": "https://example.org/other",
                                 "title": "另一条来源"}]}]},
        ],
    }


@pytest.mark.asyncio
async def test_native_search_protocol_and_structured_sources():
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json=response_payload())

    assert hasattr(web_search, "AliyunSearch"), "缺少阿里云原生联网适配器"
    async with web_search.AliyunSearch(config(), transport=httpx.MockTransport(handler)) as search:
        results = await search.search("服饰  退货\n行业惯例", max_results=10)
    assert len(requests) == 1
    request = requests[0]
    assert str(request.url) == config().dashscope_base_url + "/responses"
    assert request.headers["Authorization"] == "Bearer test-aliyun-key"
    body = json.loads(request.content)
    assert body["model"] == "qwen3.8-flash"
    assert body["tools"] == [{"type": "web_search"}]
    assert body["tool_choice"] == "required"
    assert body["reasoning"] == {"effort": "none"}
    assert body["stream"] is False and body["max_output_tokens"] <= 1600
    assert "服饰 退货 行业惯例" in json.dumps(body, ensure_ascii=False)
    assert [r.url for r in results] == ["https://example.org/policy", "https://example.org/other"]
    assert results[0].snippet == "仅供参考的检索片段"
    assert results[1].title == "另一条来源" and results[1].snippet == ""
    assert all(r.published_at is None and r.retrieved_at.tzinfo for r in results)
    assert results.usage["total_tokens"] == 150
    assert results.usage["tool_usage"] == {"web_search": {"count": 1}}
    assert results.summary.startswith("模型生成的解释")


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["no_tool", "failed_tool", "message_only_urls"])
async def test_model_text_is_not_search_evidence(change):
    payload = response_payload()
    if change in {"no_tool", "message_only_urls"}:
        payload["output"] = payload["output"][1:]
    else:
        payload["output"][0]["status"] = "failed"
    assert hasattr(web_search, "AliyunSearch"), "缺少原生联网来源校验"
    async with web_search.AliyunSearch(config(), transport=httpx.MockTransport(
            lambda r: httpx.Response(200, json=payload))) as search:
        with pytest.raises(web_search.WebSearchError) as caught:
            await search.search("行业惯例")
    assert caught.value.code == "search_provenance_missing"
    assert caught.value.usage["total_tokens"] == 150


@pytest.mark.asyncio
async def test_invalid_urls_duplicates_and_result_cap():
    payload = response_payload()
    payload["output"][0]["action"]["sources"] = [
        {"url": u} for u in ["javascript:alert(1)", "file:///secret", "https://user:pw@a.example/",
                             "https://a.example/1", "https://a.example/1", "https://b.example/2",
                             "https://c.example/3", "https://d.example/4"]]
    assert hasattr(web_search, "AliyunSearch"), "缺少搜索来源 URL 校验"
    async with web_search.AliyunSearch(config(), transport=httpx.MockTransport(
            lambda r: httpx.Response(200, json=payload))) as search:
        results = await search.search("行业惯例", max_results=99)
    assert [r.url for r in results] == ["https://a.example/1", "https://b.example/2", "https://c.example/3"]


@pytest.mark.asyncio
@pytest.mark.parametrize("status,uncertain", [(401, False), (429, False), (503, True)])
async def test_http_failures_do_not_retry(status, uncertain):
    sent = []

    def handler(request):
        sent.append(request)
        return httpx.Response(status, json={"error": {"message": "no secret in errors"}})

    assert hasattr(web_search, "AliyunSearch"), "缺少阿里云搜索错误分类"
    async with web_search.AliyunSearch(config(), transport=httpx.MockTransport(handler)) as search:
        with pytest.raises(web_search.WebSearchError) as caught:
            await search.search("行业惯例")
    assert caught.value.uncertain is uncertain and len(sent) == 1
    assert "test-aliyun-key" not in str(caught.value)


@pytest.mark.asyncio
async def test_timeout_is_unknown_and_response_saved_before_parse():
    assert hasattr(web_search, "AliyunSearch"), "缺少响应留存及未知结果处理"

    def timeout(request):
        raise httpx.ReadTimeout("transport interrupted", request=request)

    async with web_search.AliyunSearch(config(), transport=httpx.MockTransport(timeout)) as search:
        with pytest.raises(web_search.WebSearchError) as caught:
            await search.search("行业惯例")
    assert caught.value.uncertain
    saved = []
    payload = response_payload()
    payload["output"] = []
    async with web_search.AliyunSearch(config(), response_sink=saved.append,
            transport=httpx.MockTransport(lambda r: httpx.Response(200, json=payload))) as search:
        with pytest.raises(web_search.WebSearchError):
            await search.search("行业惯例")
    assert saved == [payload]


def test_reuses_key_and_separates_search_from_answer_model():
    cfg = config()
    assert cfg.web_search_configured
    assert not cfg.tavily_api_key.get_secret_value()
    assert cfg.web_search_model == "qwen3.8-flash"
    assert cfg.answer_model == "qwen3.7-plus"
    cfg.dashscope_api_key = type(cfg.dashscope_api_key)("")
    assert not cfg.web_search_configured


def test_search_config_changes_invalidate_queued_authorization():
    cfg = Settings(_env_file=None)
    service = JobService(None, cfg, None)
    before = service.provider_config_hash()
    cfg.web_search_model = "different-search-model"
    assert service.provider_config_hash() != before


@pytest.mark.asyncio
async def test_worker_factory_keeps_cloud_gate():
    from app.jobs.worker import default_search

    cfg = config()
    assert default_search(cfg) is None
    cfg.cloud_enabled = True
    search = default_search(cfg)
    try:
        assert search.provider == "aliyun"
    finally:
        await search.http.aclose()


@pytest.mark.asyncio
async def test_search_smoke_reserves_before_send_and_records_native_usage(tmp_path, monkeypatch):
    import scripts.smoke_cloud as smoke

    ledger_path = tmp_path / "cloud-ledger.json"
    monkeypatch.setattr(smoke, "LEDGER_FILE", ledger_path)
    monkeypatch.setattr(smoke, "LOCK_FILE", tmp_path / "cloud-ledger.lock")
    monkeypatch.setattr(smoke, "get_settings", config)

    def handler(request):
        stored = json.loads(ledger_path.read_text(encoding="utf-8"))
        assert stored["search"]["sent"] == 1
        assert stored["entries"][0]["state"] == "dispatched"
        return httpx.Response(200, json=response_payload())

    create = web_search.create_search
    monkeypatch.setattr(web_search, "create_search", lambda cfg, **kw: create(
        cfg, transport=httpx.MockTransport(handler), **kw))
    with pytest.raises(SystemExit) as caught:
        await smoke.run_smoke(False, only_search=True)
    assert caught.value.code == 0
    ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    assert ledger["text"]["sent"] == ledger["embedding"]["sent"] == 0
    entry = ledger["entries"][0]
    assert entry["state"] == "succeeded"
    assert entry["provider"] == "aliyun" and entry["model"] == "qwen3.8-flash"
    assert entry["usage"]["total_tokens"] == 150
    assert (tmp_path / entry["response_file"]).exists()
    # 重复显式执行也不能重置搜索额度或重新外发。
    with pytest.raises(SystemExit, match="预算拒绝"):
        await smoke.run_smoke(False, only_search=True)


def test_native_summary_is_separate_from_verbatim_evidence():
    from app.chat.prompts import build_web_advice_prompt

    summary = "建议先核实客户是否在平台申请售后。"
    text = build_web_advice_prompt("如何协助客户", [], "没有内部案例", search_summary=summary)
    assert summary in text
    assert "联网模型摘要（非网页原文，需核实）" in text
