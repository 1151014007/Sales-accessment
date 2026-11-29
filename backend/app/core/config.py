from functools import lru_cache
import os
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    """字段名与根目录 .env.example / 交接包中文 ENV 模板一致。"""

    model_config = SettingsConfigDict(
        env_file=ROOT / ".env", extra="ignore", populate_by_name=True,
        alias_generator=str.upper, hide_input_in_errors=True,
    )

    app_env: str = "development"
    api_port: int = 18006
    web_port: int = 18086
    db_port: int = 15437
    postgres_user: str = "training"
    postgres_db: str = "sales_training"
    postgres_password: SecretStr = Field(default=SecretStr(""), repr=False)
    database_url: str = Field(default="", repr=False)
    test_database_url: str = Field(default="", repr=False)
    session_secret: SecretStr = Field(default=SecretStr(""), repr=False)
    bootstrap_admin_username: str = "admin"
    bootstrap_admin_password: SecretStr = Field(default=SecretStr(""), repr=False)
    cookie_secure: bool = False
    cookie_session_name: str = "training_session"
    cookie_csrf_name: str = "training_csrf"
    cors_origins: str = "http://127.0.0.1:18086,http://localhost:18086"
    local_root: Path = ROOT / ".local"

    # 聊天模型：用户已选定的 Token Plan 路线，不擅自更换。
    aliyun_api_profile: str = "token_plan"
    dashscope_api_key: SecretStr = Field(default=SecretStr(""), repr=False)
    dashscope_base_url: str = "https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1"
    answer_model: str = "qwen3.7-plus"

    # 文本向量：硅基流动 BAAI/bge-m3，1024 维。
    text_embedding_provider: str = "siliconflow"
    text_embedding_api_key: SecretStr = Field(default=SecretStr(""), repr=False)
    text_embedding_base_url: str = "https://api.siliconflow.cn/v1"
    text_embedding_model: str = "BAAI/bge-m3"
    text_embedding_dimension: int = 1024

    # 原生联网复用同一 Token Plan Key；Tavily 仅为可选替换。
    web_search_enabled: bool = False
    web_search_provider: str = "aliyun"
    web_search_model: str = Field(default="qwen3.8-flash", min_length=1)
    tavily_api_key: SecretStr = Field(default=SecretStr(""), repr=False)
    tavily_base_url: str = "https://api.tavily.com"

    # 云调用默认关闭；限额是内部预算，不冒充供应商硬性扣费封顶。
    cloud_enabled: bool = False
    cloud_bulk_enabled: bool = False
    cloud_daily_call_limit: int = 0
    cloud_daily_token_limit: int = 0
    cloud_max_concurrency: int = 1
    cloud_smoke_text_max_calls: int = 4
    cloud_smoke_embedding_max_calls: int = 2
    cloud_smoke_search_max_calls: int = 1
    llm_timeout_seconds: int = 60
    job_lease_seconds: int = 120
    job_heartbeat_seconds: int = 30

    # 业务规则；服务端固定检查。
    first_exam_wait_hours: int = 168
    retake_wait_hours: int = 24
    exam_original_count: int = 16
    exam_generated_count: int = 4
    exam_objective_max_score: int = 60
    exam_subjective_max_score: int = 40
    generate_batch_max_questions: int = 5
    rag_top_k: int = 5
    chat_history_messages: int = 6
    chat_input_max_chars: int = 4000
    rag_context_max_chars: int = 12000
    import_max_bytes: int = 10 * 1024 * 1024

    @model_validator(mode="after")
    def validate_profile(self):
        origin = "https://token-plan.cn-beijing.maas.aliyuncs.com"
        if self.aliyun_api_profile != "token_plan":
            raise ValueError("Only the user-selected Token Plan profile is configured")
        parsed = urlsplit(self.dashscope_base_url)
        if f"{parsed.scheme}://{parsed.netloc}" != origin or parsed.username or parsed.query:
            raise ValueError("The selected profile requires its matching service origin")
        if self.dashscope_base_url.rstrip("/") != origin + "/compatible-mode/v1":
            raise ValueError("The chat base requires /compatible-mode/v1")
        if self.text_embedding_provider != "siliconflow":
            raise ValueError("Text embeddings use the verified SiliconFlow provider")
        if self.text_embedding_dimension != 1024:
            raise ValueError("BGE-M3 text embeddings must stay at 1024 dimensions")
        if self.web_search_provider not in {"aliyun", "tavily"}:
            raise ValueError("Search provider must be aliyun or tavily")
        if min(self.cloud_daily_call_limit, self.cloud_daily_token_limit) < 0:
            raise ValueError("Internal limits cannot be negative")
        if self.cookie_session_name != "training_session" or self.cookie_csrf_name != "training_csrf":
            raise ValueError("Cookie names are fixed to avoid localhost collisions")
        return self

    def validate_runtime(self):
        if not self.database_url or len(self.session_secret.get_secret_value()) < 32:
            raise ValueError("Prepare the independent database and session configuration first")
        if self.app_env == "production" and not self.cookie_secure:
            raise ValueError("Production requires HTTPS and secure cookies")

    @property
    def chat_configured(self) -> bool:
        return bool(self.dashscope_api_key.get_secret_value())

    @property
    def embedding_configured(self) -> bool:
        return bool(self.text_embedding_api_key.get_secret_value())

    @property
    def web_search_configured(self) -> bool:
        key = self.dashscope_api_key if self.web_search_provider == "aliyun" else self.tavily_api_key
        return bool(self.web_search_enabled and key.get_secret_value())


@lru_cache
def get_settings() -> Settings:
    return Settings(_env_file=os.getenv("TRAINING_ENV_FILE", str(ROOT / ".env")))
