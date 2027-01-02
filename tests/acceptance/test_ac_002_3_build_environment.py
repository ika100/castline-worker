"""AC-002.3 (guard): the build command gets the mode's credential only, never the other one."""

from __future__ import annotations

import json
from typing import Any

import pytest

ENV_BUILD = """
import json, os, sys
claim = json.load(sys.stdin)
open(sys.argv[1], "w").write(json.dumps(dict(os.environ)))
print(json.dumps({"schema": 1, "outcome": "done", "admission_value": claim["admission_value"]}))
"""


def _build_env(harness: Any) -> dict[str, str]:
    out = harness.tmp / "env.json"
    argv = harness.script("env_build", ENV_BUILD) + [str(out)]
    fake = harness.control()
    assert harness.run(harness.worker(fake, argv)) == 0
    env: dict[str, str] = json.loads(out.read_text())
    return env


def test_ac_002_3_subscription_env_has_no_api_key(harness: Any) -> None:  # AC-002.3
    harness.monkeypatch.setenv("CASTLINE_CLAUDE_AUTH", "subscription")
    harness.monkeypatch.setenv("ANTHROPIC_API_KEY", "paid-api-key-in-worker-env")
    env = _build_env(harness)
    assert env["CLAUDE_CODE_OAUTH_TOKEN"] == "oauth-secret-token"
    assert "ANTHROPIC_API_KEY" not in env
    assert "paid-api-key-in-worker-env" not in json.dumps(env)


def test_ac_002_3_api_key_env_has_only_the_api_key(harness: Any) -> None:  # AC-002.3
    harness.monkeypatch.setenv("CASTLINE_CLAUDE_AUTH", "api-key")
    harness.monkeypatch.setenv("ANTHROPIC_API_KEY", "paid-api-key-in-worker-env")
    env = _build_env(harness)  # CLAUDE_CODE_OAUTH_TOKEN is still set in the worker's env
    assert env["ANTHROPIC_API_KEY"] == "paid-api-key-in-worker-env"
    assert "CLAUDE_CODE_OAUTH_TOKEN" not in env
    assert "oauth-secret-token" not in json.dumps(env)


@pytest.mark.parametrize("mode", ["subscription", "api-key"])
def test_ac_002_3_build_env_via_workspace(harness: Any, mode: str) -> None:  # AC-002.3
    from castline_worker.workspace import Workspace

    harness.monkeypatch.setenv("CASTLINE_CLAUDE_AUTH", mode)
    harness.monkeypatch.setenv("ANTHROPIC_API_KEY", "key-value")
    env = Workspace(harness.worktree, harness.runtime).build_env(harness.settings())
    claude = {k for k in env if k in ("ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN")}
    expected = {"CLAUDE_CODE_OAUTH_TOKEN"} if mode == "subscription" else {"ANTHROPIC_API_KEY"}
    assert claude == expected
