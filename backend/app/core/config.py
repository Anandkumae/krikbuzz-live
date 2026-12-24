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
    simulator_interval_seconds: float = Field(default=2, gt=0, le=3)
    simulator_lock_ttl_seconds: int = Field(default=15, ge=3)
    simulator_max_overs: int = Field(default=20, gt=0)
    jwt_secret: SecretStr = SecretStr("replace-with-at-least-32-random-bytes")
    access_token_expire_minutes: int = Field(default=60, gt=0)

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
