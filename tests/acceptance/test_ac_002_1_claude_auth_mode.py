"""AC-002.1: the `claude_auth_mode` check; an invalid mode holds the worker without a claim."""

from __future__ import annotations

import http.server
import json
import threading
import time
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

ORDER = ["claude_auth_mode", "claude_credential", "proxy_anthropic", "proxy_github"]
MISSING_FIX = "set CASTLINE_CLAUDE_AUTH to subscription or api-key (it is missing)"
NEITHER_FIX = "set CASTLINE_CLAUDE_AUTH to subscription or api-key (its value is neither)"
CREDENTIAL_FIRST_FIX = "set CASTLINE_CLAUDE_AUTH first: it decides which Claude credential is used"
PASTED = "sk-ant-pasted-into-the-wrong-variable"

# (value of CASTLINE_CLAUDE_AUTH or None for unset, expected one-line fix)
INVALID = [
    pytest.param(None, MISSING_FIX, id="unset"),
    pytest.param("", MISSING_FIX, id="empty"),
    pytest.param("token", NEITHER_FIX, id="other"),
    pytest.param("Subscription", NEITHER_FIX, id="case-sensitive"),
    pytest.param("API-KEY", NEITHER_FIX, id="case-sensitive-api-key"),
    pytest.param(PASTED, NEITHER_FIX, id="credential-in-the-wrong-variable"),
]


def _ok_transport() -> httpx.MockTransport:
    return httpx.MockTransport(lambda request: httpx.Response(200))


def _set_mode(harness: Any, value: str | None) -> None:
    if value is None:
        harness.monkeypatch.delenv("CASTLINE_CLAUDE_AUTH", raising=False)
    else:
        harness.monkeypatch.setenv("CASTLINE_CLAUDE_AUTH", value)


def _settings(harness: Any) -> Any:
    """Settings() must not raise for a missing or other mode: that is a state, not a failure."""
    from pydantic import ValidationError

    try:
        return harness.settings()
    except ValidationError as exc:
        message = f"Settings() must accept any CASTLINE_CLAUDE_AUTH value: {exc}"
        raise AssertionError(message) from exc


def _worker(harness: Any, fake: Any, argv: list[str]) -> Any:
    _settings(harness)
    return harness.worker(fake, argv)


def _report(harness: Any) -> Any:
    from castline_worker import checks

    return checks.run_checks(_settings(harness), transport=_ok_transport())


@pytest.mark.parametrize("mode", ["subscription", "api-key"])
def test_ac_002_1_valid_mode_reports_ok_first(harness: Any, mode: str) -> None:  # AC-002.1
    harness.monkeypatch.setenv("CASTLINE_CLAUDE_AUTH", mode)
    harness.monkeypatch.setenv("ANTHROPIC_API_KEY", "key")
    report = _report(harness)
    assert [c.name for c in report.checks] == ORDER
    mode_check = report.checks[0]
    assert mode_check.status == "ok" and mode_check.fix is None
    assert all(c.status == "ok" for c in report.checks)


def test_ac_002_1_mode_is_matched_after_strip(harness: Any) -> None:  # AC-002.1
    _set_mode(harness, " subscription ")
    assert {c.name: c for c in _report(harness).checks}["claude_auth_mode"].status == "ok"


@pytest.mark.parametrize(("value", "fix"), INVALID)
def test_ac_002_1_invalid_mode_fails_with_a_one_line_fix(  # AC-002.1
    harness: Any, value: str | None, fix: str
) -> None:
    _set_mode(harness, value)
    harness.monkeypatch.setenv("ANTHROPIC_API_KEY", "api-key-secret-value")
    settings = _settings(harness)  # never raises: no default, but no start failure either
    assert settings.claude_auth_mode is None
    assert settings.claude_credential() is None
    from castline_worker import checks

    report = checks.run_checks(settings, transport=_ok_transport())
    assert [c.name for c in report.checks] == ORDER
    by_name = {c.name: c for c in report.checks}
    assert by_name["claude_auth_mode"].status == "fail"
    assert by_name["claude_auth_mode"].fix == fix
    # the credential check points at the mode and fails, whatever credentials are present
    assert by_name["claude_credential"].status == "fail"
    assert by_name["claude_credential"].fix == CREDENTIAL_FIRST_FIX
    assert by_name["proxy_anthropic"].status == "ok" and by_name["proxy_github"].status == "ok"
    for check in report.checks:
        if check.fix is None:
            continue
        assert "\n" not in check.fix and len(check.fix) <= 200
        # a wrong value is never echoed (it may be a credential in the wrong variable)
        for secret in (value, "api-key-secret-value", "oauth-secret-token"):
            if secret:
                assert secret not in check.fix


def test_ac_002_1_no_default_mode(harness: Any) -> None:  # AC-002.1
    _set_mode(harness, None)
    settings = _settings(harness)
    assert settings.claude_auth_mode is None
    assert {c.name: c for c in _report(harness).checks}["claude_auth_mode"].status == "fail"


@pytest.mark.parametrize("value", [None, "token"])
def test_ac_002_1_invalid_mode_worker_holds_and_claims_nothing(  # AC-002.1
    harness: Any, value: str | None
) -> None:
    marker = harness.tmp / "built"
    argv = harness.script(
        "marker_build", 'import sys\nopen(sys.argv[1], "w").write("built")\nprint("{}")\n'
    ) + [str(marker)]
    _set_mode(harness, value)
    fake = harness.control()
    worker = _worker(harness, fake, argv)
    harness.sleep_stop_after = 5
    code = harness.run(worker)
    assert code == 99  # stopped by the test: the worker was still holding
    assert not marker.exists()
    assert fake.claims == [] and fake.tokens == [] and fake.outcomes == []
    assert harness.sleeps.count(15) >= 5  # naps CLAIM_IDLE_SECONDS
    assert not worker.ready.is_set()
    assert fake.checks, "the checks are reported though the worker claims nothing"
    body = json.loads(fake.checks[0].content)
    assert [c["name"] for c in body["checks"]] == ORDER
    by_name = {c["name"]: c for c in body["checks"]}
    assert by_name["claude_auth_mode"]["status"] == "fail"
    assert by_name["claude_auth_mode"]["fix"] == (MISSING_FIX if value is None else NEITHER_FIX)
    assert body["sdlc_foundry_version"] == "v9.9.9"  # all checks and the version are reported


def test_ac_002_1_invalid_mode_checks_repeat_every_ten_minutes(  # AC-002.1
    harness: Any, outcome_build: list[str]
) -> None:
    _set_mode(harness, None)
    fake = harness.control()
    harness.sleep_stop_after = 40
    assert harness.run(_worker(harness, fake, outcome_build)) == 99
    assert 600 in harness.sleeps
    assert len(fake.checks) >= 1
    assert fake.claims == []


def test_ac_002_1_invalid_mode_is_logged_without_the_value(harness: Any) -> None:  # AC-002.1
    from structlog.testing import capture_logs

    _set_mode(harness, PASTED)
    fake = harness.control()
    harness.sleep_stop_after = 2
    with capture_logs() as logs:
        harness.run(_worker(harness, fake, ["true"]))
    events = [e for e in logs if e.get("event") == "claude_auth_mode_invalid"]
    assert events, "the hold logs claude_auth_mode_invalid"
    assert events[0]["reason"] == "not subscription or api-key"
    assert PASTED not in json.dumps(logs, default=str)


def test_ac_002_1_terminate_ends_the_hold(harness: Any) -> None:  # AC-002.1
    _set_mode(harness, None)
    fake = harness.control()
    worker = _worker(harness, fake, ["true"])
    errors: list[BaseException] = []

    def life() -> None:
        try:
            worker.run()
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    thread = threading.Thread(target=life, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline and harness.sleeps.count(15) < 2:
        time.sleep(0.01)
    assert harness.sleeps.count(15) >= 2, "the worker holds"
    worker.terminate()
    thread.join(timeout=10)
    assert not thread.is_alive(), "terminate() ends the hold"
    assert errors == []
    assert harness.exit_codes == []  # it wipes and returns without calling exit
    assert fake.claims == [] and fake.outcomes == []


def test_ac_002_1_invalid_mode_is_never_ready_in_the_service(  # AC-002.1
    monkeypatch: pytest.MonkeyPatch, harness: Any
) -> None:
    seen: list[str] = []
    bodies: list[bytes] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            seen.append(self.path)
            length = int(self.headers.get("content-length") or 0)
            bodies.append(self.rfile.read(length))
            self.send_response(204)
            self.send_header("X-Castline-Reason", "none ready")
            self.end_headers()

        def log_message(self, *args: object) -> None:
            return

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("CASTLINE_CONTROL_URL", f"http://127.0.0.1:{server.server_address[1]}")
    monkeypatch.setenv("CASTLINE_CLAUDE_AUTH", "token")
    try:
        from castline_worker.main import app

        with TestClient(app) as client:
            assert client.get("/health").status_code == 200
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline and not any(p.endswith("/checks") for p in seen):
                time.sleep(0.05)
            assert any(p.endswith("/checks") for p in seen), "the checks are reported"
            time.sleep(0.3)
            waiting = client.get("/ready")
            assert waiting.status_code == 503
            assert waiting.json() == {"status": "waiting for control"}
            assert client.get("/health").status_code == 200
        assert not any(p.startswith("/v1/slots/claim") or "/claims/" in p for p in seen)
        report = json.loads(bodies[[p.endswith("/checks") for p in seen].index(True)])
        by_name = {c["name"]: c for c in report["checks"]}
        assert by_name["claude_auth_mode"]["status"] == "fail"
    finally:
        server.shutdown()
