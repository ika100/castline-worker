"""A whole worker life: the fake model reaches the build command only when honoured."""

from __future__ import annotations

import json
import os
from typing import Any

import pytest

PATH_BUILD = """
import json, os, sys
claim = json.load(sys.stdin)
print(json.dumps({"schema": 1, "outcome": "done", "admission_value": claim["admission_value"],
                  "build_path": os.environ.get("PATH", "")}))
"""


def _build_path(harness: Any) -> str:
    fake = harness.control()
    argv = harness.script("path_build", PATH_BUILD)
    assert harness.run(harness.worker(fake, argv)) == 0
    return str(json.loads(fake.outcomes[0].content)["build_path"])


def test_the_build_gets_the_fake_first_on_path_only_with_the_ack(
    harness: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CASTLINE_FAKE_MODEL", "1")
    monkeypatch.setenv("CASTLINE_FAKE_MODEL_ACK", "owner/repo")
    monkeypatch.setenv("CASTLINE_FAKE_MODEL_DIR", "/fake-model-dir")
    path = _build_path(harness)
    assert path.split(":")[0] == "/fake-model-dir"
    assert "/fake-model-dir" not in os.environ["PATH"]  # the worker process keeps its own PATH


def test_the_build_keeps_the_real_path_without_the_ack(
    harness: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CASTLINE_FAKE_MODEL", "1")
    monkeypatch.setenv("CASTLINE_FAKE_MODEL_ACK", "someone/else")
    monkeypatch.setenv("CASTLINE_FAKE_MODEL_DIR", "/fake-model-dir")
    assert "/fake-model-dir" not in _build_path(harness)


def test_the_build_keeps_the_real_path_by_default(harness: Any) -> None:
    assert _build_path(harness) == os.environ["PATH"]
