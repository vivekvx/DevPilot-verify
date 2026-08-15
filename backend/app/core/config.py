from __future__ import annotations

import logging
from functools import lru_cache

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_DEV_SECRET = "dev-only-change-in-production"

logger = logging.getLogger("agentrail.config")


class Settings(BaseSettings):
    environment: str = Field(default="development", validation_alias="ENV")
    database_url: str = "sqlite:////tmp/agentrail.db"
    secret_key: str = _DEV_SECRET
    access_token_expire_minutes: int = 60 * 24 * 7  # 7 days
    algorithm: str = "HS256"

    # Observability + CORS
    log_level: str = "INFO"
    allowed_origins: str = "http://localhost:3000,https://frontend-seven-eta-91.vercel.app"  # comma-separated

    # Durable checkpointing (LangGraph PostgresSaver)
    postgres_url: str | None = None
    checkpoint_enabled: bool = False

    # Policy-as-code
    policy_file_path: str = "backend/policies/default.yaml"
    risk_policy_file_path: str = "backend/policies/risk.yaml"
    decision_policy_file_path: str = "backend/policies/decision.yaml"

    # External patch ingestion — repo_path allowlist for POST /runs/verify_patch.
    # Comma-separated. Empty (the default) fails closed: no repo_path is accepted.
    allowed_repo_roots: str = Field(
        default="", validation_alias="AGENTRAIL_ALLOWED_REPO_ROOTS"
    )

    # Test execution — argv[0]-only allowlist for POST /runs/verify_patch's
    # test_command. Comma-separated. Empty (the default) fails closed: test
    # execution is disabled entirely.
    allowed_test_commands: str = Field(
        default="", validation_alias="AGENTRAIL_ALLOWED_TEST_COMMANDS"
    )

    @property
    def is_production(self) -> bool:
        return self.environment.strip().lower() == "production"

    @property
    def origins_list(self) -> list[str]:
        return [o.strip() for o in self.allowed_origins.split(",") if o.strip()]

    @property
    def allowed_repo_roots_list(self) -> list[str]:
        return [r.strip() for r in self.allowed_repo_roots.split(",") if r.strip()]

    @property
    def allowed_test_commands_list(self) -> list[str]:
        return [c.strip() for c in self.allowed_test_commands.split(",") if c.strip()]

    @field_validator("algorithm")
    @classmethod
    def _restrict_algorithm(cls, v: str) -> str:
        if v not in {"HS256", "HS384", "HS512"}:
            raise ValueError("algorithm must be HS256, HS384, or HS512")
        return v

    @model_validator(mode="after")
    def _enforce_secret_key(self) -> "Settings":
        if len(self.secret_key) < 16:
            raise ValueError("SECRET_KEY must be at least 16 characters")
        if self.secret_key == _DEV_SECRET:
            if self.is_production:
                raise ValueError(
                    "SECRET_KEY must be changed from its default in production "
                    "(ENV=production). Generate one: "
                    'python -c "import secrets; print(secrets.token_hex(32))"'
                )
            logger.warning(
                "SECRET_KEY is using the insecure default. Set SECRET_KEY before deploying."
            )
        if self.checkpoint_enabled and self.is_production and not self.postgres_url:
            raise ValueError(
                "POSTGRES_URL is required in production when CHECKPOINT_ENABLED=true"
            )
        return self

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()
