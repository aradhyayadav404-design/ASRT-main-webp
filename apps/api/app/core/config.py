import os
from functools import lru_cache
from typing import List

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

DEV_JWT_PLACEHOLDER = "CHANGE_ME_LOCAL_DEV_ONLY_REPLACE_IN_PRODUCTION"
KNOWN_WEAK_PASSWORDS = {
    "asrt_local_dev_password",
    "postgres",
    "password",
    "changeme",
    "CHANGE_ME",
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "../../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    asrt_env: str = "development"
    asrt_log_level: str = "INFO"

    # Database: PostgreSQL 16 REQUIRED in production; SQLite dev fallback allowed ONLY in development/test
    database_url: str = "sqlite+aiosqlite:///./asrt_dev.db"
    database_url_sync: str = "sqlite:///./asrt_dev.db"
    db_pool_size: int = 10
    db_max_overflow: int = 20
    db_pool_recycle_seconds: int = 1800

    # Redis / Background Task Queue (ARQ)
    # Single-process test hosts can share their web process with the scheduler.
    run_embedded_worker: bool = Field(default_factory=lambda: (
        os.getenv("RENDER") == "true" and os.getenv("WEB_CONCURRENCY", "1") == "1"
    ))
    shared_rate_limit_enabled: bool = False
    redis_url: str = "redis://localhost:6379/0"

    # Security & Rate Limiting
    jwt_secret_key: str = DEV_JWT_PLACEHOLDER
    credentials_encryption_key: str = ""
    jwt_algorithm: str = "HS256"
    jwt_access_token_expire_minutes: int = 60

    max_json_body_bytes: int = 1_048_576  # 1 MB for standard JSON requests
    max_upload_body_bytes: int = 10_485_760  # 10 MB for media upload endpoints
    rate_limit_enabled: bool = True
    rate_limit_default_per_minute: int = 120
    rate_limit_auth_per_minute: int = 10
    rate_limit_public_write_per_minute: int = 15

    bootstrap_owner_email: str = ""
    bootstrap_owner_password: str = ""
    # Strictly disabled by default; MUST remain false in production (fail-fast enforced)
    enable_local_dev_auth_helpers: bool = False
    # Max age of ARC Discord server membership verification before failing closed
    discord_membership_verification_ttl_hours: int = Field(default=168, ge=1, le=168)

    # URLs & Explicit Trusted CORS Origins (no wildcard in production)
    frontend_url: str = "http://127.0.0.1:3000"
    backend_url: str = "http://127.0.0.1:8000"
    cors_origins: str = "http://127.0.0.1:3000,http://localhost:3000"

    # Steam OpenID (Server-Side)
    steam_openid_realm: str = "http://127.0.0.1:8000"
    steam_openid_return_url: str = "http://127.0.0.1:8000/api/v1/auth/steam/callback"
    steam_web_api_key: str = ""

    # Discord OAuth2 & Official ASRT Discord Bot
    discord_application_id: str = ""
    discord_client_id: str = ""
    discord_client_secret: str = ""
    discord_redirect_uri: str = "http://127.0.0.1:8000/api/v1/auth/discord/callback"
    discord_bot_token: str = ""
    discord_guild_id: str = ""

    # Official iRacing OAuth2 / Data API (currently paused for new client registrations by iRacing)
    iracing_client_id: str = ""
    iracing_client_secret: str = ""
    iracing_redirect_uri: str = "http://127.0.0.1:8000/api/v1/auth/iracing/callback"

    # Future ARC Bot & AI Services
    arc_webhook_signing_secret: str = ""
    ai_portrait_provider: str = "disabled"
    ai_portrait_endpoint: str = ""
    ai_portrait_api_key: str = ""

    # Media Storage
    media_storage_backend: str = Field(default_factory=lambda: "database" if os.getenv("RENDER") == "true" else "local")
    media_local_root: str = "./storage/uploads"

    @property
    def cors_origin_list(self) -> List[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.lower().startswith("sqlite")

    @property
    def is_production(self) -> bool:
        return self.asrt_env.lower() == "production"

    def validate_production_readiness(self) -> None:
        """
        Fail fast on startup when running in production with unsafe defaults,
        weak secrets, wildcard CORS, or SQLite fallback.
        """
        if not self.is_production:
            return

        errors: list[str] = []

        # 1. Production MUST use PostgreSQL (no silent SQLite fallback)
        if self.is_sqlite or not self.database_url.lower().startswith("postgresql"):
            errors.append(
                "DATABASE_URL must be a PostgreSQL connection string in production; SQLite fallback is forbidden."
            )
        if self.database_url_sync.lower().startswith("sqlite") or not self.database_url_sync.lower().startswith(
            "postgresql"
        ):
            errors.append(
                "DATABASE_URL_SYNC must be a PostgreSQL connection string in production."
            )

        # 2. Reject weak/placeholder DB credentials embedded in URL
        for weak in KNOWN_WEAK_PASSWORDS:
            if f":{weak}@" in self.database_url or f":{weak}@" in self.database_url_sync:
                errors.append(
                    "Database URL contains a known weak/default development password."
                )
                break

        # 3. Require strong JWT signing secret
        secret = (self.jwt_secret_key or "").strip()
        if (
            not secret
            or "CHANGE_ME" in secret.upper()
            or secret == DEV_JWT_PLACEHOLDER
            or len(secret) < 32
        ):
            errors.append(
                "JWT_SECRET_KEY must be set to a strong random secret (>= 32 characters) in production."
            )

        # 4. Require explicit trusted CORS origins (never wildcard)
        origins = self.cors_origin_list
        if not origins or any("*" in o for o in origins):
            errors.append(
                "CORS_ORIGINS must specify explicit trusted origins without wildcards in production."
            )

        # 5. Reject weak bootstrap owner password if configured
        if self.bootstrap_owner_password and len(self.bootstrap_owner_password) < 12:
            errors.append(
                "BOOTSTRAP_OWNER_PASSWORD must be at least 12 characters in production."
            )

        # 6. Local development auth helper endpoints MUST NEVER be enabled in production
        if self.enable_local_dev_auth_helpers:
            errors.append(
                "ENABLE_LOCAL_DEV_AUTH_HELPERS must be false in production."
            )

        if errors:
            joined = " | ".join(errors)
            raise RuntimeError(f"Production configuration validation failed: {joined}")


@lru_cache
def get_settings() -> Settings:
    return Settings()
