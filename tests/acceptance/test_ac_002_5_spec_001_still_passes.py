"""AC-002.5 (guard): spec 001's behaviour holds with CASTLINE_CLAUDE_AUTH set explicitly."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

HERE = Path(__file__).parent


def test_ac_002_5_the_harness_sets_the_auth_mode_for_every_spec_001_test(  # AC-002.5
    harness: Any,
) -> None:
    import os

    assert os.environ["CASTLINE_CLAUDE_AUTH"] == "subscription"
    assert harness.settings().claude_auth_mode == "subscription"
    # no spec 001 acceptance test removes the variable: none relies on a default
    for path in HERE.glob("test_ac_001_*.py"):
        text = path.read_text()
        assert 'delenv("CASTLINE_CLAUDE_AUTH"' not in text, path.name
        assert "delenv('CASTLINE_CLAUDE_AUTH'" not in text, path.name


@pytest.mark.parametrize("mode", ["subscription", "api-key"])
def test_ac_002_5_one_unit_life_with_the_mode_set(  # AC-002.5
    harness: Any, outcome_build: list[str], mode: str
) -> None:
    harness.monkeypatch.setenv("CASTLINE_CLAUDE_AUTH", mode)
    harness.monkeypatch.setenv("ANTHROPIC_API_KEY", "key")
    fake = harness.control()
    assert harness.run(harness.worker(fake, outcome_build)) == 0
    assert len(fake.claims) == 1 and len(fake.outcomes) == 1
    body = json.loads(fake.checks[0].content)
    by_name = {c["name"]: c["status"] for c in body["checks"]}
    assert by_name["claude_credential"] == "ok"  # the mode picks the credential variable
    assert {"claude_credential", "proxy_anthropic", "proxy_github"} <= set(by_name)
