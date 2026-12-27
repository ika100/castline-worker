"""Worker settings, read exclusively from environment variables (docs/env-vars.md)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Loaded lazily by `get_settings()`; never at import of `main`."""

    model_config = SettingsConfigDict(extra="ignore")

    control_url: str = Field(validation_alias="CASTLINE_CONTROL_URL", min_length=1)
    worker_auth: SecretStr = Field(validation_alias="CASTLINE_WORKER_AUTH")
    worker_id: str = Field(validation_alias="HOSTNAME", min_length=1, max_length=253)
    https_proxy: str = Field(validation_alias="HTTPS_PROXY", min_length=1)
    no_proxy: str = Field(default="", validation_alias="NO_PROXY")
    claude_auth_mode: Literal["subscription", "api-key"] = Field(
        default="subscription", validation_alias="CASTLINE_CLAUDE_AUTH"
    )
    claude_code_oauth_token: SecretStr | None = Field(
        default=None, validation_alias="CLAUDE_CODE_OAUTH_TOKEN"
    )
    anthropic_api_key: SecretStr | None = Field(default=None, validation_alias="ANTHROPIC_API_KEY")
    claude_credential_expires_at: str | None = Field(
        default=None, validation_alias="CASTLINE_CLAUDE_CREDENTIAL_EXPIRES_AT"
    )
    worktree_dir: Path = Field(
        default=Path("/tmp/castline/worktree"),  # noqa: S108  # nosec B108 - overridable default
        validation_alias="CASTLINE_WORKTREE_DIR",
    )
    runtime_dir: Path = Field(
        default=Path("/tmp/castline/runtime"),  # noqa: S108  # nosec B108 - overridable default
        validation_alias="CASTLINE_RUNTIME_DIR",
    )
    # Test-only (install e2e): a fake `claude` replaces the model for the build command, honoured
    # only when CASTLINE_FAKE_MODEL_ACK names the claim's repo (castline_worker.fake_model).
    fake_model: bool = Field(default=False, validation_alias="CASTLINE_FAKE_MODEL")
    fake_model_ack: str | None = Field(default=None, validation_alias="CASTLINE_FAKE_MODEL_ACK")
    fake_model_dir: Path = Field(
        default=Path("/app/fake-model"), validation_alias="CASTLINE_FAKE_MODEL_DIR"
    )
    sdlc_foundry_version_file: Path = Field(
        default=Path("/app/sdlc-foundry.version"),
        validation_alias="CASTLINE_SDLC_FOUNDRY_VERSION_FILE",
    )

    def claude_credential(self) -> SecretStr | None:
        """The one Claude credential of the configured auth mode."""
        if self.claude_auth_mode == "api-key":
            return self.anthropic_api_key
        return self.claude_code_oauth_token


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
