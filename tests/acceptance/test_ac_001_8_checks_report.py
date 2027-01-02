"""AC-001.8: pod-local checks at start and every 10 minutes."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest


def _ok_transport(seen: list[httpx.Request]) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200)

    return httpx.MockTransport(handler)


def test_ac_001_8_all_ok_report(harness: Any) -> None:  # AC-001.8
    from castline_worker import checks

    harness.monkeypatch.setenv("CASTLINE_CLAUDE_CREDENTIAL_EXPIRES_AT", "2027-02-01T00:00:00Z")
    seen: list[httpx.Request] = []
    report = checks.run_checks(harness.settings(), transport=_ok_transport(seen))
    by_name = {c.name: c for c in report.checks}
    assert set(by_name) == {
        "claude_auth_mode",
        "claude_credential",
        "proxy_anthropic",
        "proxy_github",
    }
    assert all(c.status == "ok" and c.fix is None for c in report.checks)
    assert {r.url.host for r in seen} == {"api.anthropic.com", "github.com"}
    assert report.sdlc_foundry_version == "v9.9.9"
    assert report.claude_credential_expires_at is not None
    assert str(report.claude_credential_expires_at).startswith("2027-02-01")


def test_ac_001_8_missing_credential_fails_with_one_line_fix(harness: Any) -> None:  # AC-001.8
    from castline_worker import checks

    harness.monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN")
    report = checks.run_checks(harness.settings(), transport=_ok_transport([]))
    cred = {c.name: c for c in report.checks}["claude_credential"]
    assert cred.status == "fail"
    assert cred.fix and "CLAUDE_CODE_OAUTH_TOKEN" in cred.fix
    assert "\n" not in cred.fix and len(cred.fix) <= 200
    assert report.claude_credential_expires_at is None  # unreadable expiry is null


def test_ac_001_8_api_key_mode_reads_the_api_key_variable(harness: Any) -> None:  # AC-001.8
    from castline_worker import checks

    harness.monkeypatch.setenv("CASTLINE_CLAUDE_AUTH", "api-key")
    harness.monkeypatch.setenv("ANTHROPIC_API_KEY", "key")
    harness.monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN")
    report = checks.run_checks(harness.settings(), transport=_ok_transport([]))
    assert {c.name: c for c in report.checks}["claude_credential"].status == "ok"
    harness.monkeypatch.delenv("ANTHROPIC_API_KEY")
    report = checks.run_checks(harness.settings(), transport=_ok_transport([]))
    cred = {c.name: c for c in report.checks}["claude_credential"]
    assert cred.status == "fail" and "ANTHROPIC_API_KEY" in (cred.fix or "")


def test_ac_001_8_unreachable_host_fails_the_check(harness: Any) -> None:  # AC-001.8
    from castline_worker import checks

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "github.com":
            raise httpx.ConnectError("refused")
        return httpx.Response(404)  # any HTTP answer is ok

    report = checks.run_checks(harness.settings(), transport=httpx.MockTransport(handler))
    by_name = {c.name: c for c in report.checks}
    assert by_name["proxy_anthropic"].status == "ok"
    assert by_name["proxy_github"].status == "fail"
    assert "github.com" in (by_name["proxy_github"].fix or "")


def test_ac_001_8_posted_body_matches_the_contract(  # AC-001.8
    harness: Any, outcome_build: list[str]
) -> None:
    fake = harness.control()
    assert harness.run(harness.worker(fake, outcome_build)) == 0
    assert fake.checks, "the checks are reported"
    request = fake.checks[0]
    assert request.method == "POST"
    assert request.url.path == "/v1/workers/worker-pod-0/checks"
    assert request.headers["authorization"] == "Bearer worker-auth-secret-value"
    body = json.loads(request.content)
    assert body["sdlc_foundry_version"] == "v9.9.9"
    assert {c["name"] for c in body["checks"]} == {
        "claude_auth_mode",
        "claude_credential",
        "proxy_anthropic",
        "proxy_github",
    }
    for check in body["checks"]:
        assert check["status"] in ("ok", "fail")
        assert check["fix"] is None or len(check["fix"]) <= 200
    assert "claude_credential_expires_at" in body


def test_ac_001_8_checks_repeat_every_ten_minutes(  # AC-001.8
    harness: Any, outcome_build: list[str]
) -> None:
    fake = harness.control()
    fake.claim_answers = [
        httpx.Response(204, headers={"X-Castline-Reason": "none ready"}) for _ in range(60)
    ]
    assert harness.run(harness.worker(fake, outcome_build)) == 0
    assert 600 in harness.sleeps  # the checks loop waits 10 minutes between reports
    assert len(fake.checks) >= 2


@pytest.mark.parametrize(
    ("answer", "ok"),
    [(httpx.Response(204), True), (httpx.Response(500), False)],
)
def test_ac_001_8_client_post_checks(  # AC-001.8
    harness: Any, answer: httpx.Response, ok: bool
) -> None:
    from castline_worker import control
    from castline_worker.models import ChecksReport

    report = ChecksReport(
        sdlc_foundry_version="v1",
        checks=[{"name": "claude_credential", "status": "ok", "fix": None}],
        claude_credential_expires_at=None,
    )

    class Stub:
        @staticmethod
        def handler(request: httpx.Request) -> httpx.Response:
            return answer

    client = harness.client(Stub())
    if ok:
        client.post_checks(report)
    else:
        with pytest.raises(control.ControlUnavailable):
            client.post_checks(report)


def test_ac_001_8_models_enforce_the_contract_rules() -> None:  # AC-001.8
    from pydantic import ValidationError

    from castline_worker.models import Check, ChecksReport

    with pytest.raises(ValidationError):
        Check(name="x", status="maybe", fix=None)  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        Check(name="x", status="fail", fix="x" * 201)
    with pytest.raises(ValidationError):
        ChecksReport.model_validate({"checks": [], "claude_credential_expires_at": None})
