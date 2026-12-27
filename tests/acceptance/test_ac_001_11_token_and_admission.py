"""AC-001.11: fresh item token before expiry; admission value on every claim call, memory only."""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

# Waits until the token file holds the refreshed token, and reports what it saw.
REFRESH_BUILD = """
import json, os, pathlib, sys, time
claim = json.load(sys.stdin)
runtime = pathlib.Path(os.environ["GIT_CONFIG_GLOBAL"]).parent
deadline = time.time() + 20
seen = ""
while time.time() < deadline:
    token_file = runtime / "gh-token"
    seen = token_file.read_text().strip() if token_file.exists() else ""
    if seen.endswith("item-token-2"):
        break
    time.sleep(0.05)
print(json.dumps({"schema": 1, "outcome": "done", "admission_value": claim["admission_value"],
                  "seen": seen}))
"""

# Scans the disk areas and the environment for secrets and reports where it found them.
LEAK_BUILD = """
import json, os, pathlib, sys
claim = json.load(sys.stdin)
secrets = ["admission-secret-value", "worker-auth-secret-value"]
found = []
for root in sys.argv[1:]:
    for path in pathlib.Path(root).rglob("*"):
        if path.is_file():
            data = path.read_text(errors="ignore")
            found += [f"{path.name}:{s}" for s in secrets if s in data]
env_hits = [k for k, v in os.environ.items() if any(s in v for s in secrets)]
env_names = sorted(os.environ)
print(json.dumps({"schema": 1, "outcome": "done", "admission_value": claim["admission_value"],
                  "disk": found, "env_hits": env_hits, "env_names": env_names,
                  "stdin_issue": claim.get("issue"), "gh_token": os.environ.get("GH_TOKEN")}))
"""

MARKER_BUILD = """
import sys
open(sys.argv[1], "w").write("built")
print("{}")
"""


def test_ac_001_11_token_is_refreshed_while_the_build_runs(harness: Any) -> None:  # AC-001.11
    fake = harness.control()
    fake.token_lifetime = timedelta(minutes=5)  # < 10 minutes left at once
    fake.token_answers = []
    argv = harness.script("refresh_build", REFRESH_BUILD)

    original = fake.handler

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/token") and fake.tokens_issued >= 1:
            fake.token_lifetime = timedelta(hours=1)
        return original(request)

    fake.handler = handler  # type: ignore[method-assign]
    assert harness.run(harness.worker(fake, argv)) == 0
    assert len(fake.tokens) >= 2
    outcome = json.loads(fake.outcomes[0].content)
    assert outcome["seen"].endswith("item-token-2"), "the build continued with the fresh token"


def test_ac_001_11_token_calls_carry_admission_value(  # AC-001.11
    harness: Any,
) -> None:
    fake = harness.control()
    harness.run(harness.worker(fake, harness.script("b", MARKER_BUILD) + [str(harness.tmp / "m")]))
    assert fake.tokens
    for request in fake.tokens + fake.outcomes:
        assert request.headers["x-castline-admission-value"] == "admission-secret-value"
        assert request.headers["authorization"] == "Bearer worker-auth-secret-value"
    for request in fake.tokens:
        assert request.method == "POST"
        assert request.url.path == "/v1/claims/claim-1/token"
        assert json.loads(request.content) == {"worker_id": "worker-pod-0"}


def test_ac_001_11_token_403_ends_the_build_and_the_life(  # AC-001.11
    harness: Any, sleep_build: list[str], gone: Any
) -> None:
    fake = harness.control()
    fake.token_answers = [
        httpx.Response(403, json={"detail": {"code": "claim_not_held", "message": "no"}})
    ]
    pidfile = harness.tmp / "t.pid"
    code = harness.run(harness.worker(fake, sleep_build + [str(pidfile)]))
    assert code == 1
    assert fake.outcomes == []
    if pidfile.exists():
        assert gone(int(pidfile.read_text()))


def test_ac_001_11_client_mint_token_maps_answers(harness: Any) -> None:  # AC-001.11
    from castline_worker import control
    from castline_worker.models import Claim

    fake = harness.control()
    client = harness.client(fake)
    claim = Claim.model_validate(fake.claim_doc)
    token = client.mint_token(claim)
    assert token.token == "item-token-1"
    assert token.permissions["actions"] == "write"
    fake.token_answers = [
        httpx.Response(403, json={"detail": {"code": "claim_not_held", "message": "no"}})
    ]
    with pytest.raises(control.ClaimNotHeld):
        client.mint_token(claim)
    fake.token_answers = [httpx.Response(500)]
    with pytest.raises(control.ControlUnavailable):
        client.mint_token(claim)


def test_ac_001_11_build_env_has_the_item_token_but_no_auth(  # AC-001.11
    harness: Any,
) -> None:
    argv = harness.script("leak_build", LEAK_BUILD) + [str(harness.worktree), str(harness.runtime)]
    fake = harness.control()
    assert harness.run(harness.worker(fake, argv)) == 0
    outcome = json.loads(fake.outcomes[0].content)
    assert outcome["disk"] == []
    assert outcome["env_hits"] == []
    assert "CASTLINE_WORKER_AUTH" not in outcome["env_names"]
    # sdlc-foundry 6.0.0's build command reads GitHub only from GH_TOKEN: the claim's item token
    assert outcome["gh_token"] == "item-token-1"
    assert "GITHUB_TOKEN" not in outcome["env_names"]


def test_ac_001_11_secrets_never_logged(  # AC-001.11
    harness: Any, capfd: pytest.CaptureFixture[str]
) -> None:
    fake = harness.control()
    harness.run(harness.worker(fake, harness.script("b", MARKER_BUILD) + [str(harness.tmp / "m")]))
    captured = capfd.readouterr()
    text = captured.out + captured.err
    for secret in ("admission-secret-value", "worker-auth-secret-value", "item-token-1"):
        assert secret not in text


def test_ac_001_11_issue_text_comes_from_the_claim(  # AC-001.11
    harness: Any, dns_log: list[str]
) -> None:
    argv = harness.script("leak_build", LEAK_BUILD) + [str(harness.worktree), str(harness.runtime)]
    fake = harness.control()
    assert harness.run(harness.worker(fake, argv)) == 0
    outcome = json.loads(fake.outcomes[0].content)
    assert outcome["stdin_issue"] == fake.claim_doc["issue"]
    # the worker never calls GitHub (API or web) for the live issue: it resolves no GitHub name,
    # and everything else it asks control for goes through control's one base URL
    assert not [name for name in dns_log if "github" in name.lower()]
    assert {r.url.host for r in fake.requests} == {"castline-control"}


def test_ac_001_11_issue_hash_mismatch_is_not_built(  # AC-001.11
    harness: Any, claim_factory: Any
) -> None:
    marker = harness.tmp / "built"
    claim = claim_factory(harness.clock.now(), issue_sha="0" * 64)
    fake = harness.control(claim)
    code = harness.run(harness.worker(fake, harness.script("b", MARKER_BUILD) + [str(marker)]))
    assert code == 1
    assert not marker.exists()
    assert fake.outcomes == []


def test_ac_001_11_claim_model_checks_issue_sha(claim_factory: Any) -> None:  # AC-001.11
    from castline_worker.models import Claim

    good = Claim.model_validate(claim_factory())
    assert good.issue_ok()
    bad = Claim.model_validate(claim_factory(issue_sha="f" * 64))
    assert not bad.issue_ok()
    assert "admission-secret-value" not in repr(good)
    assert "admission-secret-value" not in str(good.model_dump())


def test_ac_001_11_token_files_are_private_and_replaced(harness: Any) -> None:  # AC-001.11
    from castline_worker.models import ItemToken
    from castline_worker.workspace import Workspace

    ws = Workspace(harness.worktree, harness.runtime)
    expires = harness.clock.now() + timedelta(hours=1)
    ws.write_token(
        ItemToken(token="tok-1", expires_at=expires, repos=["owner/repo"], permissions={})
    )
    ws.write_token(
        ItemToken(token="tok-2", expires_at=expires, repos=["owner/repo"], permissions={})
    )
    token_file = Path(harness.runtime) / "gh-token"
    assert token_file.read_text().strip() == "tok-2"
    assert (token_file.stat().st_mode & 0o777) == 0o600
    assert "tok-2" in (Path(harness.runtime) / "gh" / "hosts.yml").read_text()
