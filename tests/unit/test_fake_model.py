"""The test-only fake-model switch: off by default, gated by its acknowledgement, build only."""

from __future__ import annotations

from pathlib import Path

import pytest
import structlog

from castline_worker import fake_model
from castline_worker.config import Settings
from castline_worker.models import Claim

BASE = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": "/tmp/h"}  # noqa: S108


def _settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, **extra: str) -> Settings:
    for name, value in {
        "CASTLINE_CONTROL_URL": "http://castline-control",
        "CASTLINE_WORKER_AUTH": "auth-value",
        "HOSTNAME": "worker-0",
        "HTTPS_PROXY": "http://127.0.0.1:9",
        "CASTLINE_SDLC_FOUNDRY_VERSION_FILE": str(tmp_path / "version"),
    }.items():
        monkeypatch.setenv(name, value)
    for name in ("CASTLINE_FAKE_MODEL", "CASTLINE_FAKE_MODEL_ACK", "CASTLINE_FAKE_MODEL_DIR"):
        monkeypatch.delenv(name, raising=False)
    for name, value in extra.items():
        monkeypatch.setenv(name, value)
    return Settings()  # type: ignore[call-arg]


def _claim(repo: str = "o/line") -> Claim:
    return Claim.model_validate(
        {
            "schema": 1,
            "claim_id": "issue-3.1-abcdef12",
            "item": "#3",
            "repo": repo,
            "branch": "fix/issue-3",
            "admission_value": "adm",
            "lease_expires_at": "2030-01-01T00:00:00+00:00",
        }
    )


def test_off_by_default(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    s = _settings(monkeypatch, tmp_path)
    assert s.fake_model is False
    assert not fake_model.honoured(s, _claim())
    with structlog.testing.capture_logs() as logs:
        assert fake_model.build_env(s, _claim(), dict(BASE)) == BASE
        fake_model.announce(s)
    assert logs == []


@pytest.mark.parametrize("ack", [None, "", "o/other", " o/line-x"])
def test_switch_without_a_matching_ack_is_refused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, ack: str | None
) -> None:
    extra = {"CASTLINE_FAKE_MODEL": "1"}
    if ack is not None:
        extra["CASTLINE_FAKE_MODEL_ACK"] = ack
    s = _settings(monkeypatch, tmp_path, **extra)
    with structlog.testing.capture_logs() as logs:
        env = fake_model.build_env(s, _claim(), dict(BASE))
    assert env == BASE
    assert [e["event"] for e in logs] == ["fake_model_refused"]
    assert logs[0]["log_level"] == "warning"


def test_switch_with_the_ack_puts_the_fake_first_on_path(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    s = _settings(
        monkeypatch,
        tmp_path,
        CASTLINE_FAKE_MODEL="1",
        CASTLINE_FAKE_MODEL_ACK="o/line",
        CASTLINE_FAKE_MODEL_DIR="/app/fake-model",
    )
    base = dict(BASE)
    with structlog.testing.capture_logs() as logs:
        env = fake_model.build_env(s, _claim(), base)
    assert env["PATH"] == "/app/fake-model:/usr/local/bin:/usr/bin:/bin"
    assert env["HOME"] == BASE["HOME"]
    assert base == BASE  # the caller's dict is not changed
    assert [e["event"] for e in logs] == ["fake_model_used"]


def test_announce_warns_once_while_the_switch_is_set(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    s = _settings(monkeypatch, tmp_path, CASTLINE_FAKE_MODEL="true")
    with structlog.testing.capture_logs() as logs:
        fake_model.announce(s)
    assert [(e["event"], e["log_level"]) for e in logs] == [("fake_model_on", "warning")]


def test_the_fake_claude_is_shipped_executable() -> None:
    fake = Path(__file__).resolve().parents[2] / "docker" / "fake-model" / "claude"
    assert fake.is_file()
    assert fake.stat().st_mode & 0o111
