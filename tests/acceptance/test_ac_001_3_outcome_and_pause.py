"""AC-001.3: outcome sent unchanged, retried every 30 s until accepted or the lease passes."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

MARKER_BUILD = """
import sys
open(sys.argv[1], "w").write("built")
print("{}")
"""


def test_ac_001_3_outcome_is_sent_unchanged(  # AC-001.3
    harness: Any, outcome_build: list[str]
) -> None:
    from castline_worker import foundry  # noqa: F401  (module must exist)

    fake = harness.control()
    code = harness.run(harness.worker(fake, outcome_build))
    assert code == 0
    (request,) = fake.outcomes
    assert request.method == "POST"
    assert request.url.path == "/v1/claims/claim-1/outcome"
    assert request.headers["content-type"].startswith("application/json")
    assert request.headers["authorization"] == "Bearer worker-auth-secret-value"
    assert request.headers["x-castline-admission-value"] == "admission-secret-value"
    # the bytes are what the build command printed: nothing re-serialised
    body = request.content
    assert body.startswith(b"{\n   ")  # the fake build indents with 3 spaces
    parsed = json.loads(body)
    assert parsed["usage"] == {"cost_usd": 1.25, "input_tokens": 10}
    assert list(parsed)[:2] == ["schema", "outcome"]  # key order kept


@pytest.mark.parametrize("result", ["reported", "already reported", "stale"])
def test_ac_001_3_any_result_ends_the_life_with_exit_zero(  # AC-001.3
    harness: Any, outcome_build: list[str], result: str
) -> None:
    fake = harness.control()
    fake.outcome_answers = [httpx.Response(200, json={"result": result})]
    assert harness.run(harness.worker(fake, outcome_build)) == 0
    assert len(fake.outcomes) == 1


def test_ac_001_3_outcome_retried_every_30_seconds_until_accepted(  # AC-001.3
    harness: Any, outcome_build: list[str]
) -> None:
    fake = harness.control()
    fake.outcome_answers = [httpx.Response(503), httpx.Response(502)]
    assert harness.run(harness.worker(fake, outcome_build)) == 0
    assert len(fake.outcomes) == 3
    assert len({r.content for r in fake.outcomes}) == 1  # the same bytes every time
    assert harness.sleeps.count(30) >= 2


def test_ac_001_3_outcome_retries_stop_when_lease_passes(  # AC-001.3
    harness: Any, outcome_build: list[str]
) -> None:
    from datetime import datetime

    harness.advance_on = {30}  # a 30 s sleep moves the fake clock by 30 s
    fake = harness.control()
    fake.outcome_answers = [httpx.Response(503) for _ in range(10_000)]
    code = harness.run(harness.worker(fake, outcome_build))
    assert code == 1  # the dispatcher's lease expiry applies
    lease = datetime.fromisoformat(fake.claim_doc["lease_expires_at"])
    assert harness.clock.now() >= lease
    assert 2 <= len(fake.outcomes) <= 400


@pytest.mark.parametrize("reason", ["paused", "budget"])
def test_ac_001_3_claim_204_starts_no_build(harness: Any, reason: str) -> None:  # AC-001.3
    marker = harness.tmp / "built"
    argv = harness.script("marker_build", MARKER_BUILD) + [str(marker)]
    fake = harness.control()
    fake.claim_default = "204"
    fake.claim_reason = reason
    harness.sleep_stop_after = 3
    code = harness.run(harness.worker(fake, argv))
    assert code == 99  # stopped by the test: the worker was still asking
    assert not marker.exists()
    assert len(fake.claims) >= 3
    assert fake.tokens == [] and fake.outcomes == []
    assert harness.sleeps.count(15) >= 3  # asks again every 15 s


def test_ac_001_3_outcome_403_ends_the_life_with_exit_one(  # AC-001.3
    harness: Any, outcome_build: list[str]
) -> None:
    fake = harness.control()
    fake.outcome_answers = [
        httpx.Response(403, json={"detail": {"code": "claim_not_held", "message": "no"}})
    ]
    assert harness.run(harness.worker(fake, outcome_build)) == 1
    assert len(fake.outcomes) == 1


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(409, json={"detail": {"code": "outcome_refused", "message": "bad"}}),
        httpx.Response(422, json={"detail": []}),
    ],
)
def test_ac_001_3_worker_bug_answers_exit_one_without_retry(  # AC-001.3
    harness: Any, outcome_build: list[str], answer: httpx.Response
) -> None:
    fake = harness.control()
    fake.outcome_answers = [answer]
    assert harness.run(harness.worker(fake, outcome_build)) == 1
    assert len(fake.outcomes) == 1


def test_ac_001_3_report_outcome_maps_results(harness: Any) -> None:  # AC-001.3
    from castline_worker.models import Claim

    from castline_worker import control

    fake = harness.control()
    client = harness.client(fake)
    claim = Claim.model_validate(fake.claim_doc)
    raw = b'{"schema":1,"outcome":"done","admission_value":"admission-secret-value"}'
    assert client.report_outcome(claim, raw) == "reported"
    assert fake.outcomes[0].content == raw
    fake.outcome_answers = [httpx.Response(503)]
    with pytest.raises(control.ControlUnavailable):
        client.report_outcome(claim, raw)
    fake.outcome_answers = [
        httpx.Response(403, json={"detail": {"code": "claim_not_held", "message": "no"}})
    ]
    with pytest.raises(control.ClaimNotHeld):
        client.report_outcome(claim, raw)
