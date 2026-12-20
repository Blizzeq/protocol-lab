"""Central application configuration (12-factor: everything from env)."""

from functools import lru_cache
from typing import Self

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_DEFAULT_JWT_SECRET = "dev-only-insecure-jwt-secret-change-me-in-production"
_DEV_ENVIRONMENTS = frozenset({"development", "dev", "test", "testing", "local"})


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "Protocol Lab"
    environment: str = "development"

    # Infrastructure - wired up in subsequent milestones
    database_url: str | None = None
    redis_url: str | None = None

    # SQL query logging (noisy - off by default, enable for debugging)
    db_echo: bool = False

    # Auth / JWT
    # Min. 32 bytes for HS256. This is a DEV value - in production set it via env.
    jwt_secret: str = _DEFAULT_JWT_SECRET
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 60

    # CORS - frontend origins (Next.js). Comma-separated list in env.
    cors_origins: str = "http://localhost:3000"

    # Comma-separated backend origins allowed for built-in webhook self-targets
    # (/api/v1/webhooks/inbox/<id> and /api/v1/webhooks/sink/fail).
    # In dev/test environments defaults to http://localhost:8000 and http://127.0.0.1:8000.
    webhook_self_origins: str = ""

    # MCP server acts as this Protocol Lab user (a `pl_` API key). Set via env MCP_API_KEY.
    mcp_api_key: str | None = None

    @model_validator(mode="after")
    def _reject_default_jwt_secret_in_prod(self) -> Self:
        if self.environment.strip().lower() not in _DEV_ENVIRONMENTS and (
            not self.jwt_secret.strip() or self.jwt_secret == _DEFAULT_JWT_SECRET
        ):
            raise ValueError(
                "JWT_SECRET must be set to a strong non-default value when "
                f"ENVIRONMENT={self.environment!r}."
            )
        return self

    @property
    def cors_origins_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def webhook_self_origins_list(self) -> list[str]:
        configured = [o.strip() for o in self.webhook_self_origins.split(",") if o.strip()]
        if configured:
            return configured
        if self.environment.strip().lower() in _DEV_ENVIRONMENTS:
            return ["http://localhost:8000", "http://127.0.0.1:8000"]
        return []


@lru_cache
def get_settings() -> Settings:
    return Settings()
