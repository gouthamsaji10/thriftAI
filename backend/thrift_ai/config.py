"""Runtime settings, read from environment variables (prefix THRIFT_) or a .env file."""

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="THRIFT_", env_file=".env", extra="ignore")

    # Where usage logs, API keys and (later) budgets live.
    # Docker Compose sets this to Postgres; the default lets you run without Docker.
    database_url: str = "sqlite+aiosqlite:///./thrift.db"

    # The real Anthropic API is https://api.anthropic.com.
    # By default we point at the local mock so development costs nothing.
    anthropic_base_url: str = "http://localhost:8001"

    # The company's real Anthropic key. Apps never see it: they use Thrift keys instead.
    anthropic_api_key: str = Field(default="mock-key", repr=False)

    # Protects the reporting endpoints under /api (used by the dashboard in step 3).
    admin_token: str = Field(default="change-me", repr=False)

    # Automatic routing. When off, every request goes to the model the app asked for.
    routing_enabled: bool = True
    # The model that double-checks unclear requests and names new task types.
    judge_model: str = "claude-haiku-5-5"
    judge_timeout_seconds: float = 8.0
    # Retry once on the next bigger model when a cheaper model's answer clearly failed.
    escalation_enabled: bool = True

    # Showing costs in Australian dollars. The live rate is fetched daily; this fixed rate
    # is only used when the live one can't be fetched (or fx_live is false).
    fx_live: bool = True
    usd_to_aud: float = 1.50

    # Long Claude answers can take minutes, so the read timeout is generous.
    upstream_timeout_seconds: float = 600.0
    upstream_connect_timeout_seconds: float = 10.0


@lru_cache
def get_settings() -> Settings:
    return Settings()
