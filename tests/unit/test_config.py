from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from castline_worker.config import Settings

REQUIRED = {
    "CASTLINE_CONTROL_URL": "http://castline-control",
    "CASTLINE_WORKER_AUTH": "auth-secret",
    "HOSTNAME": "worker-0",
    "HTTPS_PROXY": "http://proxy:3128",
}


def _env(monkeypatch: pytest.MonkeyPatch, **extra: str) -> None:
    for key in (
        "CASTLINE_CLAUDE_AUTH",
        "CLAUDE_CODE_OAUTH_TOKEN",
        "ANTHROPIC_API_KEY",
        "NO_PROXY",
        "CASTLINE_WORKTREE_DIR",
        "CASTLINE_RUNTIME_DIR",
        "CASTLINE_SDLC_FOUNDRY_VERSION_FILE",
    ):
        monkeypatch.delenv(key, raising=False)
    for key, value in {**REQUIRED, **extra}.items():
        monkeypatch.setenv(key, value)


def test_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    _env(monkeypatch)
    s = Settings()  # type: ignore[call-arg]
    assert s.worker_id == "worker-0"
    assert s.claude_auth_mode is None
    assert s.no_proxy == ""
    assert s.worktree_dir == Path("/tmp/castline/worktree")  # noqa: S108
    assert s.sdlc_foundry_version_file == Path("/app/sdlc-foundry.version")
    assert s.claude_credential() is None


def test_secrets_stay_out_of_repr(monkeypatch: pytest.MonkeyPatch) -> None:
    _env(monkeypatch, CASTLINE_CLAUDE_AUTH="subscription", CLAUDE_CODE_OAUTH_TOKEN="oauth-secret")
    s = Settings()  # type: ignore[call-arg]
    assert "auth-secret" not in repr(s)
    assert "oauth-secret" not in repr(s)
    cred = s.claude_credential()
    assert cred is not None
    assert cred.get_secret_value() == "oauth-secret"


def test_api_key_mode_picks_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    _env(
        monkeypatch,
        CASTLINE_CLAUDE_AUTH="api-key",
        ANTHROPIC_API_KEY="key",
        CLAUDE_CODE_OAUTH_TOKEN="oauth",
    )
    cred = Settings().claude_credential()  # type: ignore[call-arg]
    assert cred is not None
    assert cred.get_secret_value() == "key"


def test_missing_required_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    _env(monkeypatch)
    monkeypatch.delenv("CASTLINE_WORKER_AUTH")
    with pytest.raises(ValidationError):
        Settings()  # type: ignore[call-arg]


def test_worker_id_max_253(monkeypatch: pytest.MonkeyPatch) -> None:
    _env(monkeypatch, HOSTNAME="a" * 253)
    assert len(Settings().worker_id) == 253  # type: ignore[call-arg]
    monkeypatch.setenv("HOSTNAME", "a" * 254)
    with pytest.raises(ValidationError):
        Settings()  # type: ignore[call-arg]


@pytest.mark.parametrize("value", ["token", "", "Subscription", "API-KEY"])
def test_other_auth_mode_loads_and_is_none(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    _env(monkeypatch, CASTLINE_CLAUDE_AUTH=value, CLAUDE_CODE_OAUTH_TOKEN="tok")
    s = Settings()  # type: ignore[call-arg]
    assert s.claude_auth_mode is None
    assert s.claude_credential() is None


def test_auth_mode_is_stripped(monkeypatch: pytest.MonkeyPatch) -> None:
    _env(monkeypatch, CASTLINE_CLAUDE_AUTH=" api-key ")
    assert Settings().claude_auth_mode == "api-key"  # type: ignore[call-arg]
