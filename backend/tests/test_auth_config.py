"""T01：配置、身份与初始化守护的真实行为测试（先失败，后实现）。"""
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from dotenv import dotenv_values

from app.core.config import ROOT, Settings
from app.core.db import assert_test_database


# --- 测试库守护 -------------------------------------------------------------

def test_assert_test_database_rejects_business_db():
    with pytest.raises(ValueError):
        assert_test_database("postgresql+asyncpg://training:pw@127.0.0.1:15437/sales_training")


def test_assert_test_database_rejects_non_postgres():
    with pytest.raises(ValueError):
        assert_test_database("sqlite:///./sales_training_test.db")


def test_assert_test_database_accepts_explicit_test_db():
    assert_test_database("postgresql+asyncpg://training:pw@127.0.0.1:15437/sales_training_test")


# --- 配置模块 ---------------------------------------------------------------

def test_settings_field_names_match_env_template():
    known = set(dotenv_values(ROOT / ".env.example"))
    fields = {name.upper() for name in Settings.model_fields}
    # 模板中的每个字段都必须能被 Settings 读取（别名一致）
    missing = {k for k in known if k not in fields and not k.startswith("POSTGRES_")
               and k not in {"API_PORT", "WEB_PORT", "DB_PORT"}}
    assert not missing, f"Settings 缺少模板字段: {missing}"


def test_settings_rejects_wrong_chat_origin():
    with pytest.raises(ValueError):
        Settings(_env_file=None, DATABASE_URL="postgresql+asyncpg://u:p@h:5432/sales_training",
                 SESSION_SECRET="x" * 40,
                 DASHSCOPE_BASE_URL="https://dashscope.aliyuncs.com/compatible-mode/v1")


def test_settings_runtime_requires_database_and_secret():
    cfg = Settings(_env_file=None, DATABASE_URL="", SESSION_SECRET="short")
    with pytest.raises(ValueError):
        cfg.validate_runtime()


# --- 匿名访问 ---------------------------------------------------------------

async def test_anonymous_business_endpoints_401(client):
    # T01 阶段已存在的受保护路由；学习/考试/管理路由在 T02-T06 加入后由各自测试覆盖。
    for path in ["/api/v1/auth/me", "/api/v1/settings/capabilities"]:
        response = await client.get(path)
        assert response.status_code == 401, path


# --- 注册与越权 -------------------------------------------------------------

async def test_register_ignores_role_and_registered_at(client):
    forged = "2020-01-01T00:00:00+00:00"
    response = await client.post("/api/v1/auth/register", json={
        "username": "learner01", "password": "learner-pass-123", "display_name": "学员一",
        "role": "admin", "registered_at": forged,
    })
    assert response.status_code == 201
    login = await client.post("/api/v1/auth/login",
                              json={"username": "learner01", "password": "learner-pass-123"})
    assert login.status_code == 200
    client.headers["X-CSRF-Token"] = client.cookies["training_csrf"]
    me = (await client.get("/api/v1/auth/me")).json()
    assert me["role"] == "learner"
    registered = datetime.fromisoformat(me["registered_at"])
    assert registered > datetime.now(timezone.utc) - timedelta(minutes=5)


async def test_register_duplicate_username_409(client):
    body = {"username": "dupe01", "password": "learner-pass-123", "display_name": "重复"}
    assert (await client.post("/api/v1/auth/register", json=body)).status_code == 201
    assert (await client.post("/api/v1/auth/register", json=body)).status_code == 409


async def test_login_wrong_password_401(client):
    await client.post("/api/v1/auth/register",
                      json={"username": "learner02", "password": "learner-pass-123", "display_name": "二"})
    response = await client.post("/api/v1/auth/login",
                                 json={"username": "learner02", "password": "not-the-right-one"})
    assert response.status_code == 401


async def test_write_without_csrf_403(client):
    await client.post("/api/v1/auth/register",
                      json={"username": "learner03", "password": "learner-pass-123", "display_name": "三"})
    await client.post("/api/v1/auth/login",
                      json={"username": "learner03", "password": "learner-pass-123"})
    client.headers.pop("X-CSRF-Token", None)
    client.cookies.clear()
    # 重新登录拿到会话，但不带 CSRF 头
    await client.post("/api/v1/auth/login",
                      json={"username": "learner03", "password": "learner-pass-123"})
    response = await client.post("/api/v1/auth/logout", json={})
    assert response.status_code == 403





# --- 初始化幂等 -------------------------------------------------------------

async def test_bootstrap_admin_repeat_keeps_password(db, settings, tmp_path):
    from app.auth.service import bootstrap_admin

    first = await bootstrap_admin(db, settings)
    assert first["created"] is True
    hash_before = first["password_hash"]
    second = await bootstrap_admin(db, settings)
    assert second["created"] is False
    assert second["password_hash"] == hash_before


def test_configure_local_preserves_existing_bytes(tmp_path: Path):
    from scripts.configure_local import configure

    env = tmp_path / ".env"
    env.write_bytes(b"SESSION_SECRET=custom-value-kept\nDASHSCOPE_API_KEY=preset-by-user\n")
    created = configure(env, template=ROOT / ".env.example")
    assert created is False
    assert env.read_bytes() == b"SESSION_SECRET=custom-value-kept\nDASHSCOPE_API_KEY=preset-by-user\n"


def test_configure_local_creates_secrets_once(tmp_path: Path):
    from scripts.configure_local import configure

    env = tmp_path / ".env"
    assert configure(env, template=ROOT / ".env.example") is True
    values = dotenv_values(env)
    assert len(values["SESSION_SECRET"]) >= 40
    assert len(values["POSTGRES_PASSWORD"]) >= 24
    assert values["DATABASE_URL"].endswith("/sales_training")
    assert values["TEST_DATABASE_URL"].endswith("/sales_training_test")
    assert values["BOOTSTRAP_ADMIN_PASSWORD"]
    # 再次运行不覆盖
    before = env.read_bytes()
    assert configure(env, template=ROOT / ".env.example") is False
    assert env.read_bytes() == before
