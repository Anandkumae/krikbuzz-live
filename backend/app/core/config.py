from pathlib import Path

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]
PROJECT_ROOT = BACKEND_DIR.parent
BACKEND_ENV_FILE = BACKEND_DIR / ".env"
PROJECT_ENV_FILE = PROJECT_ROOT / ".env"
ENV_FILE = BACKEND_ENV_FILE if BACKEND_ENV_FILE.exists() else PROJECT_ENV_FILE


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = (
        "postgresql+asyncpg://krikbuzz:local_dev_only_change_me@localhost:5434/krikbuzz"
    )
    db_pool_size: int = 5
    db_max_overflow: int = 10
    db_pool_timeout_seconds: int = 30
    db_pool_recycle_seconds: int = 1800
    redis_url: str = "redis://localhost:6380/0"
    simulator_auto_start: bool = True
    simulator_interval_seconds: float = Field(default=2, gt=0, le=3)
    simulator_lock_ttl_seconds: int = Field(default=15, ge=3)
    simulator_max_overs: int = Field(default=20, gt=0)
    websocket_outbound_queue_size: int = Field(default=256, gt=0)
    websocket_heartbeat_seconds: float = Field(default=20, gt=0)
    websocket_catchup_seconds: float = Field(default=0.25, gt=0, le=5)
    outbox_poll_interval_seconds: float = Field(default=0.1, gt=0, le=5)
    outbox_lock_ttl_seconds: int = Field(default=15, ge=3)
    jwt_secret: SecretStr = SecretStr("replace-with-at-least-32-random-bytes")
    access_token_expire_minutes: int = Field(default=60, gt=0)

    # AI provider settings (backend-only; never expose secrets to the frontend)
    ai_provider: str = Field(default="gemini", min_length=1)
    gemini_api_key: SecretStr | None = None
    gemini_model: str = Field(default="gemini-3.5-flash-lite", min_length=1)
    ai_timeout_seconds: float = Field(default=8.0, gt=0, le=60)
    ai_max_retries: int = Field(default=1, ge=0, le=5)
    ai_retry_backoff_seconds: float = Field(default=0.2, ge=0, le=10)
    ai_rate_limit_cooldown_seconds: float = Field(default=60.0, ge=5, le=3600)
    ai_rate_limit_max_cooldown_seconds: float = Field(default=1800.0, ge=60, le=86400)
    ai_daily_budget: int = Field(default=100, ge=1, le=10000)
    ai_commentary_daily_budget: int = Field(default=60, ge=0, le=10000)
    ai_commentary_min_interval_seconds: float = Field(default=15.0, ge=0, le=3600)
    ai_commentary_only_key_events: bool = True
    ai_commentary_concurrency: int = Field(default=1, ge=1, le=32)
    ai_commentary_poll_seconds: float = Field(default=0.5, gt=0, le=10)
    ai_commentary_worker_enabled: bool = True

    # Chat & endpoint rate limiting
    chat_rate_limit_max_messages: int = Field(default=5, ge=1)
    chat_rate_limit_window_seconds: int = Field(default=10, ge=1)
    endpoint_rate_limit_enabled: bool = True

    # Browser CORS and HttpOnly auth cookie settings
    cors_origins: str = "http://localhost:3000"
    auth_cookie_name: str = "krikbuzz_access_token"
    auth_cookie_secure: bool = False
    auth_cookie_samesite: str = "lax"

    # Optional Web Push (VAPID) credentials for wicket notifications
    vapid_public_key: str | None = None
    vapid_private_key: SecretStr | None = None
    vapid_subject: str = "mailto:admin@krikbuzz.local"

    # Optional CricAPI (CricketData) live feed with strict free-tier quota guardrails
    cricket_api_key: SecretStr | None = None
    cricket_api_base_url: str = "https://api.cricapi.com/v1"
    cricket_api_daily_limit: int = Field(default=80, ge=1, le=100)
    cricket_api_cache_ttl_seconds: int = Field(default=120, ge=60, le=3600)
    cricket_api_sync_cooldown_seconds: int = Field(default=60, ge=30, le=3600)
    cricket_api_timeout_seconds: float = Field(default=10.0, gt=0, le=30)
    cricket_api_auto_poll: bool = False

    @property
    def cors_origin_list(self) -> list[str]:
        origins: list[str] = []
        for raw in self.cors_origins.split(","):
            cleaned = raw.strip().strip('"').strip("'").rstrip("/")
            if cleaned:
                origins.append(cleaned)
        return origins

    @field_validator("jwt_secret")
    @classmethod
    def validate_jwt_secret(cls, value: SecretStr) -> SecretStr:
        secret = value.get_secret_value()
        if secret == "replace-with-at-least-32-random-bytes" or len(
            secret.encode("utf-8")
        ) < 32:
            raise ValueError("JWT_SECRET must be set to at least 32 random bytes")
        return value


settings = Settings()
