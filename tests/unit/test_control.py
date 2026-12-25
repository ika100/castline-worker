"""Unit tests of the control client: every row of the consumed-contract table."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest

from castline_worker import control
from castline_worker.control import ControlClient
from castline_worker.models import Check, ChecksReport, Claim

ADMISSION = "admission-secret"
AUTH = "worker-auth-secret"
NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
CLAIM_DOC: dict[str, Any] = {
    "schema": 1,
    "claim_id": "a/b c",
    "item_id": "o/r#1",
    "repo": "o/r",
    "branch": "unit/1",
    "admission_value": ADMISSION,
    "lease_expires_at": (NOW + timedelta(hours=3)).isoformat(),
}
TOKEN_DOC = {
    "token": "tok-secret",
    "expires_at": (NOW + timedelta(hours=1)).isoformat(),
    "repos": ["o/r"],
    "permissions": {"contents": "write"},
}


def make(
    answer: httpx.Response | Callable[[httpx.Request], httpx.Response],
) -> tuple[ControlClient, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return answer(request) if callable(answer) else answer

    client = ControlClient("http://control", AUTH, "w-1", transport=httpx.MockTransport(handler))
    return client, seen


def claim() -> Claim:
    return Claim.model_validate(CLAIM_DOC)


def err(status: int, code: str = "x") -> httpx.Response:
    return httpx.Response(status, json={"detail": {"code": code, "message": "m"}})


def test_claim_200_keeps_raw_bytes() -> None:
    raw = json.dumps(CLAIM_DOC, indent=4).encode()
    client, seen = make(httpx.Response(200, content=raw))
    answer = client.claim()
    assert isinstance(answer, control.Claimed)
    assert answer.raw == raw
    assert answer.claim.claim_id == "a/b c"
    request = seen[0]
    assert request.headers["authorization"] == f"Bearer {AUTH}"
    assert "x-castline-admission-value" not in request.headers
    assert json.loads(request.content) == {"worker_id": "w-1"}
    assert request.extensions["timeout"] == {"connect": 5, "read": 60, "write": 60, "pool": 60}


def test_claim_200_invalid_document_is_worker_bug() -> None:
    client, _ = make(httpx.Response(200, json={"schema": 2}))
    with pytest.raises(control.WorkerBug):
        client.claim()


def test_claim_204_reason() -> None:
    client, _ = make(httpx.Response(204, headers={"X-Castline-Reason": "idle"}))
    answer = client.claim()
    assert answer == control.NoClaim(reason="idle")


def test_claim_401() -> None:
    client, _ = make(err(401, "worker_auth"))
    with pytest.raises(control.WorkerAuthRefused):
        client.claim()


@pytest.mark.parametrize("status", [403, 404, 409, 418, 500, 503])
def test_claim_other_statuses_are_unavailable(status: int) -> None:
    client, _ = make(httpx.Response(status))
    with pytest.raises(control.ControlUnavailable):
        client.claim()


def test_claim_422_is_worker_bug_with_redacted_body() -> None:
    client, _ = make(httpx.Response(422, text=f"bad {AUTH}"))
    with pytest.raises(control.WorkerBug) as info:
        client.claim()
    assert info.value.status == 422
    assert AUTH not in info.value.body
    assert "[redacted]" in info.value.body


@pytest.mark.parametrize("exc", [httpx.ConnectError("x"), httpx.ReadTimeout("x")])
def test_transport_errors_are_unavailable(exc: Exception) -> None:
    def boom(request: httpx.Request) -> httpx.Response:
        raise exc

    client, _ = make(boom)
    with pytest.raises(control.ControlUnavailable):
        client.claim()


def test_token_201_shape_and_headers() -> None:
    client, seen = make(httpx.Response(201, json=TOKEN_DOC))
    token = client.mint_token(claim())
    assert token.token == "tok-secret"
    request = seen[0]
    assert request.url.raw_path == b"/v1/claims/a%2Fb%20c/token"
    assert request.headers["x-castline-admission-value"] == ADMISSION
    assert request.headers["authorization"] == f"Bearer {AUTH}"
    assert json.loads(request.content) == {"worker_id": "w-1"}
    assert request.extensions["timeout"]["connect"] == 5
    assert request.extensions["timeout"]["read"] == 10


def test_token_invalid_body_is_worker_bug() -> None:
    client, _ = make(httpx.Response(201, json={"token": "t"}))
    with pytest.raises(control.WorkerBug):
        client.mint_token(claim())


def test_token_403_and_401() -> None:
    client, _ = make(err(403, "claim_not_held"))
    with pytest.raises(control.ClaimNotHeld):
        client.mint_token(claim())
    client, _ = make(err(401, "worker_auth"))
    with pytest.raises(control.WorkerAuthRefused):
        client.mint_token(claim())


@pytest.mark.parametrize("status", [404, 500, 503])
def test_token_unavailable(status: int) -> None:
    client, _ = make(httpx.Response(status))
    with pytest.raises(control.ControlUnavailable):
        client.mint_token(claim())


def test_outcome_200_sends_raw_bytes_unchanged() -> None:
    raw = b'{ "schema": 1,\n  "outcome":"done", "admission_value":"x" }\n'
    client, seen = make(httpx.Response(200, json={"result": "reported"}))
    assert client.report_outcome(claim(), raw) == "reported"
    request = seen[0]
    assert request.content == raw
    assert request.headers["content-type"] == "application/json"
    assert request.headers["x-castline-admission-value"] == ADMISSION
    assert request.url.raw_path == b"/v1/claims/a%2Fb%20c/outcome"
    assert request.extensions["timeout"]["read"] == 120


def test_outcome_200_any_result_is_returned() -> None:
    client, _ = make(httpx.Response(200, json={"result": "already_reported"}))
    assert client.report_outcome(claim(), b"{}") == "already_reported"


@pytest.mark.parametrize("answer", [err(409, "outcome_refused"), httpx.Response(422, json={})])
def test_outcome_worker_bug(answer: httpx.Response) -> None:
    client, _ = make(answer)
    with pytest.raises(control.WorkerBug):
        client.report_outcome(claim(), b"{}")


def test_outcome_other_409_is_unavailable() -> None:
    client, _ = make(err(409, "something_else"))
    with pytest.raises(control.ControlUnavailable):
        client.report_outcome(claim(), b"{}")


def test_outcome_403_and_401() -> None:
    client, _ = make(err(403, "claim_not_held"))
    with pytest.raises(control.ClaimNotHeld):
        client.report_outcome(claim(), b"{}")
    client, _ = make(err(401, "worker_auth"))
    with pytest.raises(control.WorkerAuthRefused):
        client.report_outcome(claim(), b"{}")


@pytest.mark.parametrize("status", [500, 503])
def test_outcome_unavailable(status: int) -> None:
    client, _ = make(httpx.Response(status))
    with pytest.raises(control.ControlUnavailable):
        client.report_outcome(claim(), b"{}")


def test_outcome_bug_body_redacts_admission_value_and_token() -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/token"):
            return httpx.Response(201, json=TOKEN_DOC)
        detail = {"code": "outcome_refused", "message": f"{ADMISSION} tok-secret"}
        return httpx.Response(409, json={"detail": detail})

    client, _ = make(answer)
    client.mint_token(claim())
    with pytest.raises(control.WorkerBug) as info:
        client.report_outcome(claim(), b"{}")
    assert ADMISSION not in info.value.body
    assert "tok-secret" not in info.value.body


def test_secrets_never_logged() -> None:
    import structlog

    with structlog.testing.capture_logs() as logs:
        client, _ = make(httpx.Response(422, text=f"{ADMISSION} {AUTH}"))
        with pytest.raises(control.WorkerBug):
            client.report_outcome(claim(), b"{}")
    assert ADMISSION not in repr(logs)
    assert AUTH not in repr(logs)


def report() -> ChecksReport:
    return ChecksReport(
        sdlc_foundry_version="v1", checks=[Check(name="claude_credential", status="ok")]
    )


def test_checks_204_sends_report_without_admission() -> None:
    client, seen = make(httpx.Response(204))
    assert client.post_checks(report()) is None
    request = seen[0]
    assert request.url.path == "/v1/workers/w-1/checks"
    assert "x-castline-admission-value" not in request.headers
    body = json.loads(request.content)
    assert body["sdlc_foundry_version"] == "v1"
    assert body["checks"][0]["name"] == "claude_credential"
    assert request.extensions["timeout"]["read"] == 10


@pytest.mark.parametrize("status", [200, 401, 404, 422, 503])
def test_checks_non_204_is_unavailable(status: int) -> None:
    client, _ = make(httpx.Response(status))
    with pytest.raises(control.ControlUnavailable):
        client.post_checks(report())
