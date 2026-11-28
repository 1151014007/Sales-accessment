"""共享测试装置：独立 _test 库、随机 schema、禁止外部付费 HTTP。

测试库地址优先取环境变量 TEST_DATABASE_URL（便于全新库初始化复测），否则读 .env。
"""
import os
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio
from asgi_lifespan import LifespanManager
from dotenv import dotenv_values
from sqlalchemy import text
from sqlalchemy.schema import CreateSchema, DropSchema

from app.core.config import ROOT, Settings, get_settings
from app.core.db import Base, Database, assert_test_database


@pytest.fixture(autouse=True)
def no_paid_network(monkeypatch):
    """自动化测试禁止任何外部付费 HTTP；仅允许本机回环。"""
    original = httpx.AsyncClient._send_single_request

    async def guarded(client, request):
        transport = client._transport_for_url(request.url)
        if isinstance(transport, httpx.AsyncHTTPTransport) and request.url.host not in {
            "127.0.0.1", "localhost", "::1",
        }:
            raise RuntimeError("External paid HTTP is disabled in automated tests")
        return await original(client, request)

    monkeypatch.setattr(httpx.AsyncClient, "_send_single_request", guarded)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_database_url() -> str:
    return os.environ.get("TEST_DATABASE_URL") or dotenv_values(ROOT / ".env").get(
        "TEST_DATABASE_URL", "")


@pytest_asyncio.fixture
async def db():
    url = test_database_url()
    assert_test_database(url)
    schema = "test_" + uuid4().hex
    database = Database(url, schema)
    async with database.engine.begin() as conn:
        # 全新测试库可能尚未启用扩展：建表（含 VECTOR 列）前安全启用
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        await conn.execute(CreateSchema(schema))
        await conn.run_sync(Base.metadata.create_all)
    yield database
    async with database.engine.begin() as conn:
        await conn.execute(DropSchema(schema, cascade=True))
    await database.close()


@pytest.fixture
def settings(db, tmp_path):
    test_url = test_database_url()
    return Settings(
        _env_file=None,
        DATABASE_URL=test_url,
        SESSION_SECRET="isolated-training-test-secret-0123456789abcdef",
        BOOTSTRAP_ADMIN_USERNAME="admin",
        BOOTSTRAP_ADMIN_PASSWORD="bootstrap-test-admin-pass",
        LOCAL_ROOT=str(tmp_path / "local"),
        # 云与批量默认关闭；测试永远不触发真实外部调用。
        CLOUD_ENABLED=False,
        CLOUD_BULK_ENABLED=False,
        CLOUD_DAILY_CALL_LIMIT=0,
        CLOUD_DAILY_TOKEN_LIMIT=0,
        DASHSCOPE_API_KEY="",
        TEXT_EMBEDDING_API_KEY="",
        TAVILY_API_KEY="",
    )


@pytest.fixture
def clock():
    """可控时钟；默认返回真实时间，测试可 push 到指定时刻。"""
    from app.core.clock import TestClock

    return TestClock()


@pytest_asyncio.fixture
async def app(db, settings, clock):
    from app.main import create_app

    return create_app(settings, db, clock=clock)


@pytest_asyncio.fixture
async def client(app):
    async with LifespanManager(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as http:
            yield http


async def register_and_login(client, username, password="learner-pass-123"):
    response = await client.post("/api/v1/auth/register", json={
        "username": username, "password": password, "display_name": username,
    })
    assert response.status_code == 201, response.text
    login = await client.post("/api/v1/auth/login",
                              json={"username": username, "password": password})
    assert login.status_code == 200, login.text
    client.headers["X-CSRF-Token"] = client.cookies["training_csrf"]
    return client


@pytest_asyncio.fixture
async def learner_headers(client):
    await register_and_login(client, "learner_fixture")
    return dict(client.headers)


@pytest_asyncio.fixture
async def admin_headers(db, settings, client):
    from app.auth.service import bootstrap_admin

    await bootstrap_admin(db, settings)
    login = await client.post("/api/v1/auth/login", json={
        "username": settings.bootstrap_admin_username,
        "password": settings.bootstrap_admin_password.get_secret_value(),
    })
    assert login.status_code == 200, login.text
    client.headers["X-CSRF-Token"] = client.cookies["training_csrf"]
    return dict(client.headers)
