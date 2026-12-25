"""AC-001.9: the outcome carries usage, cost and run record unchanged; no worker notification."""

from __future__ import annotations

import json
from typing import Any

import pytest

BUILD_TEMPLATE = """
import json, sys
claim = json.load(sys.stdin)
doc = {{
    "schema": 1,
    "outcome": "{outcome}",
    "admission_value": claim["admission_value"],
    "usage": {{"cost_usd": 3.5, "input_tokens": 1200, "output_tokens": 300}},
    "run_record": {{"run_id": "r-1", "steps": [{{"name": "plan", "done": True}}]}},
    "last_pushed_head": "abc123",
}}
sys.stdout.write(json.dumps(doc, separators=(",", ":")) + "\\n")
"""

BAD_BUILD = """
import json, sys
claim = json.load(sys.stdin)
doc = {{"schema": {schema}, "outcome": "{outcome}", "admission_value": {admission}}}
print(json.dumps(doc))
"""


@pytest.mark.parametrize(
    "outcome", ["ready-to-land", "done", "escalated", "unfinished", "usage-limit"]
)
def test_ac_001_9_outcome_is_reported_with_usage_and_run_record(  # AC-001.9
    harness: Any, outcome: str
) -> None:
    argv = harness.script(f"build_{outcome}", BUILD_TEMPLATE.format(outcome=outcome))
    fake = harness.control()
    assert harness.run(harness.worker(fake, argv)) == 0
    (request,) = fake.outcomes
    body = json.loads(request.content)
    assert body["outcome"] == outcome
    assert body["usage"]["cost_usd"] == 3.5
    assert body["run_record"]["steps"] == [{"name": "plan", "done": True}]
    assert body["last_pushed_head"] == "abc123"
    # byte for byte what the build printed, compact separators included
    assert b'"schema":1,"outcome"' in request.content


ENV_BUILD = """
import json, os, sys
claim = json.load(sys.stdin)
print(json.dumps({"schema": 1, "outcome": "done", "admission_value": claim["admission_value"],
                  "env_names": sorted(os.environ)}))
"""


def test_ac_001_9_worker_sends_no_notification(  # AC-001.9
    harness: Any, dns_log: list[str]
) -> None:
    import re

    fake = harness.control()
    assert harness.run(harness.worker(fake, harness.script("env_build", ENV_BUILD))) == 0
    # no notification channel is configured in the build's environment
    names = json.loads(fake.outcomes[0].content)["env_names"]
    channel = re.compile(r"NOTIF|WEBHOOK|SLACK|SMTP|MAIL|PAGERDUTY|TELEGRAM", re.I)
    assert not [n for n in names if channel.search(n)]
    # the only names this process resolves belong to the proxy, never to a notification service
    assert set(dns_log) <= {"127.0.0.1", "localhost"}
    paths = {r.url.path for r in fake.requests}
    assert paths <= {
        "/v1/slots/claim",
        "/v1/claims/claim-1/token",
        "/v1/claims/claim-1/outcome",
        "/v1/workers/worker-pod-0/checks",
    }
    assert {r.url.host for r in fake.requests} == {"castline-control"}


@pytest.mark.parametrize(
    ("schema", "outcome", "admission"),
    [
        (2, "done", '"admission-secret-value"'),
        (1, "merged", '"admission-secret-value"'),
        (1, "done", '"another-items-value"'),
        (1, "done", '"' + "x" * 4097 + '"'),
    ],
)
def test_ac_001_9_outcome_breaking_a_rule_is_not_sent(  # AC-001.9
    harness: Any, schema: int, outcome: str, admission: str
) -> None:
    argv = harness.script(
        "bad_build", BAD_BUILD.format(schema=schema, outcome=outcome, admission=admission)
    )
    fake = harness.control()
    assert harness.run(harness.worker(fake, argv)) == 1  # a worker bug: log and exit
    assert fake.outcomes == []


def test_ac_001_9_build_without_outcome_sends_nothing(harness: Any) -> None:  # AC-001.9
    argv = harness.script("crash_build", "import sys\nsys.stderr.write('boom')\nsys.exit(3)\n")
    fake = harness.control()
    assert harness.run(harness.worker(fake, argv)) == 1
    assert fake.outcomes == []


def test_ac_001_9_check_outcome_rules(claim_factory: Any) -> None:  # AC-001.9
    from castline_worker.models import Claim, check_outcome_rules

    claim = Claim.model_validate(claim_factory())
    good = json.dumps(
        {"schema": 1, "outcome": "done", "admission_value": "admission-secret-value", "usage": {}}
    ).encode()
    assert check_outcome_rules(good, claim) == []
    for doc in (
        {"schema": 2, "outcome": "done", "admission_value": "admission-secret-value"},
        {"schema": 1, "outcome": "nope", "admission_value": "admission-secret-value"},
        {"schema": 1, "outcome": "done", "admission_value": "other"},
        {"schema": 1, "outcome": "done", "admission_value": "x" * 4097},
    ):
        assert check_outcome_rules(json.dumps(doc).encode(), claim)
    assert check_outcome_rules(b"not json", claim)
