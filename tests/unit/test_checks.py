from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from castline_worker.checks import run_checks
from castline_worker.config import Settings

BASE = {
    "CASTLINE_CONTROL_URL": "http://castline-control",
    "CASTLINE_WORKER_AUTH": "auth-secret",
    "HOSTNAME": "worker-0",
    "HTTPS_PROXY": "http://127.0.0.1:9",
}


def _settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, **extra: str) -> Settings:
    for key in (
        "CASTLINE_CLAUDE_AUTH",
        "CLAUDE_CODE_OAUTH_TOKEN",
        "ANTHROPIC_API_KEY",
        "CASTLINE_CLAUDE_CREDENTIAL_EXPIRES_AT",
    ):
        monkeypatch.delenv(key, raising=False)
    version = tmp_path / "version"
    version.write_text("v1.2.3\n")
    env = {
        **BASE,
        "CASTLINE_CLAUDE_AUTH": "subscription",
        "CASTLINE_SDLC_FOUNDRY_VERSION_FILE": str(version),
        **extra,
    }
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    return Settings()  # type: ignore[call-arg]


def _ok(request: httpx.Request) -> httpx.Response:
    return httpx.Response(503)


def _by_name(settings: Settings, transport: httpx.BaseTransport | None = None) -> dict:  # type: ignore[type-arg]
    transport = transport or httpx.MockTransport(_ok)
    return {c.name: c for c in run_checks(settings, transport).checks}


def test_four_checks_in_order_auth_mode_first(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    s = _settings(monkeypatch, tmp_path, CLAUDE_CODE_OAUTH_TOKEN="tok")
    report = run_checks(s, httpx.MockTransport(_ok))
    assert [c.name for c in report.checks] == [
        "claude_auth_mode",
        "claude_credential",
        "proxy_anthropic",
        "proxy_github",
    ]
    assert report.checks[0].status == "ok" and report.checks[0].fix is None


def test_auth_mode_missing_fix(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for value in ("", None):
        s = _settings(monkeypatch, tmp_path, CLAUDE_CODE_OAUTH_TOKEN="tok")
        if value is None:
            monkeypatch.delenv("CASTLINE_CLAUDE_AUTH")
        else:
            monkeypatch.setenv("CASTLINE_CLAUDE_AUTH", value)
        checks = _by_name(Settings())  # type: ignore[call-arg]
        assert checks["claude_auth_mode"].status == "fail"
        assert checks["claude_auth_mode"].fix == (
            "set CASTLINE_CLAUDE_AUTH to subscription or api-key (it is missing)"
        )
        assert checks["claude_credential"].fix == (
            "set CASTLINE_CLAUDE_AUTH first: it decides which Claude credential is used"
        )
        assert s.claude_auth_mode == "subscription"


def test_auth_mode_other_value_fix_never_echoes_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    s = _settings(
        monkeypatch,
        tmp_path,
        CASTLINE_CLAUDE_AUTH="sekrit-Subscription",
        CLAUDE_CODE_OAUTH_TOKEN="tok-value",
        ANTHROPIC_API_KEY="key-value",
    )
    checks = _by_name(s)
    assert checks["claude_auth_mode"].fix == (
        "set CASTLINE_CLAUDE_AUTH to subscription or api-key (its value is neither)"
    )
    for check in checks.values():
        for text in ("sekrit", "tok-value", "key-value"):
            assert text not in (check.fix or "")


def test_subscription_credential_present(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    s = _settings(monkeypatch, tmp_path, CLAUDE_CODE_OAUTH_TOKEN="tok")
    cred = _by_name(s)["claude_credential"]
    assert cred.status == "ok" and cred.fix is None


def test_subscription_credential_absent_names_variable_and_secret(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    s = _settings(monkeypatch, tmp_path, ANTHROPIC_API_KEY="key")
    cred = _by_name(s)["claude_credential"]
    assert cred.status == "fail"
    assert cred.fix == (
        "set CLAUDE_CODE_OAUTH_TOKEN in the castline-claude secret "
        "(CASTLINE_CLAUDE_AUTH=subscription)"
    )


def test_api_key_credential_present_and_absent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    s = _settings(monkeypatch, tmp_path, CASTLINE_CLAUDE_AUTH="api-key", ANTHROPIC_API_KEY="key")
    assert _by_name(s)["claude_credential"].status == "ok"
    s = _settings(
        monkeypatch, tmp_path, CASTLINE_CLAUDE_AUTH="api-key", CLAUDE_CODE_OAUTH_TOKEN="tok"
    )
    cred = _by_name(s)["claude_credential"]
    assert cred.status == "fail" and "ANTHROPIC_API_KEY" in (cred.fix or "")


def test_empty_credential_counts_as_absent(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    s = _settings(monkeypatch, tmp_path, CLAUDE_CODE_OAUTH_TOKEN="")
    assert _by_name(s)["claude_credential"].status == "fail"


def test_any_http_answer_is_ok_and_uses_head(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(403)

    s = _settings(monkeypatch, tmp_path)
    checks = _by_name(s, httpx.MockTransport(handler))
    assert checks["proxy_anthropic"].status == "ok"
    assert checks["proxy_github"].status == "ok"
    assert {r.method for r in seen} == {"HEAD"}
    assert {r.url.host for r in seen} == {"api.anthropic.com", "github.com"}


def test_unreachable_proxy_fails_with_one_line_fix(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ProxyError("refused")

    s = _settings(monkeypatch, tmp_path)
    checks = _by_name(s, httpx.MockTransport(handler))
    for name, host in (("proxy_anthropic", "api.anthropic.com"), ("proxy_github", "github.com")):
        fix = checks[name].fix or ""
        assert checks[name].status == "fail"
        assert "HTTPS_PROXY" in fix and host in fix
        assert "\n" not in fix and len(fix) <= 200


def test_unset_proxy_fails_without_connecting(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    called: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        called.append(request)
        return httpx.Response(200)

    s = _settings(monkeypatch, tmp_path)
    s.https_proxy = ""
    checks = _by_name(s, httpx.MockTransport(handler))
    assert not called
    assert checks["proxy_anthropic"].status == "fail"
    assert "HTTPS_PROXY" in (checks["proxy_github"].fix or "")


def test_expiry_parsed_or_null(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    transport = httpx.MockTransport(_ok)
    s = _settings(
        monkeypatch, tmp_path, CASTLINE_CLAUDE_CREDENTIAL_EXPIRES_AT="2027-02-01T00:00:00Z"
    )
    expires = run_checks(s, transport).claude_credential_expires_at
    assert expires is not None and expires.isoformat().startswith("2027-02-01T00:00:00")
    for raw in ("", "not a date"):
        s = _settings(monkeypatch, tmp_path, CASTLINE_CLAUDE_CREDENTIAL_EXPIRES_AT=raw)
        assert run_checks(s, transport).claude_credential_expires_at is None
    s = _settings(monkeypatch, tmp_path)
    assert run_checks(s, transport).claude_credential_expires_at is None


def test_version_is_stripped_file_content(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    s = _settings(monkeypatch, tmp_path)
    assert run_checks(s, httpx.MockTransport(_ok)).sdlc_foundry_version == "v1.2.3"
