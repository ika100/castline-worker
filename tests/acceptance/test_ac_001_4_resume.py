"""AC-001.4: a resume claim is checked out at exactly resume_commit; nothing from the run store."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any

import pytest

HEAD_BUILD = """
import json, os, subprocess, sys
claim = json.load(sys.stdin)
head = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
branch = subprocess.run(
    ["git", "rev-parse", "--abbrev-ref", "HEAD"], capture_output=True, text=True
).stdout.strip()
content = open("file.txt").read()
print(json.dumps({
    "schema": 1, "outcome": "done", "admission_value": claim["admission_value"],
    "head": head, "branch": branch, "content": content,
    "env_names": sorted(os.environ),
}))
"""


def _git(cwd: Path, *args: str) -> str:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.com",
    }
    out = subprocess.run(
        ["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True
    )
    return out.stdout.strip()


@pytest.fixture()
def remote(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """A bare repo standing in for github.com/owner/repo, reached through url.insteadOf."""
    work = tmp_path / "seed"
    work.mkdir()
    _git(work, "init", "-q", "-b", "main")
    (work / "file.txt").write_text("main\n")
    _git(work, "add", ".")
    _git(work, "commit", "-q", "-m", "main")
    _git(work, "checkout", "-q", "-b", "unit/12")
    (work / "file.txt").write_text("checkpoint\n")
    _git(work, "commit", "-q", "-am", "checkpoint")
    checkpoint = _git(work, "rev-parse", "HEAD")
    (work / "file.txt").write_text("later\n")
    _git(work, "commit", "-q", "-am", "later")
    later = _git(work, "rev-parse", "HEAD")
    main = _git(work, "rev-parse", "main")
    base = tmp_path / "remote"
    (base / "owner").mkdir(parents=True)
    _git(tmp_path, "clone", "-q", "--bare", str(work), str(base / "owner" / "repo.git"))
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", f"url.file://{base}/.insteadOf")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "https://github.com/")
    monkeypatch.setenv("GIT_AUTHOR_NAME", "t")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "t@example.com")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "t")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "t@example.com")
    return {"checkpoint": checkpoint, "later": later, "main": main}


def test_ac_001_4_resume_builds_on_exactly_the_resume_commit(  # AC-001.4
    harness: Any, remote: dict[str, str], claim_factory: Any
) -> None:
    import json

    argv = harness.script("head_build", HEAD_BUILD)
    claim = claim_factory(
        harness.clock.now(), resume=True, resume_commit=remote["checkpoint"], branch="unit/12"
    )
    fake = harness.control(claim)
    assert harness.run(harness.worker(fake, argv)) == 0
    outcome = json.loads(fake.outcomes[0].content)
    # not the later commit the branch tip is on: exactly the commit the hand-off names
    assert outcome["head"] == remote["checkpoint"]
    assert outcome["head"] != remote["later"]
    assert outcome["branch"] == "unit/12"
    assert outcome["content"] == "checkpoint\n"


def test_ac_001_4_build_sees_no_run_store_and_only_control_is_called(  # AC-001.4
    harness: Any, remote: dict[str, str], claim_factory: Any
) -> None:
    import json

    argv = harness.script("head_build", HEAD_BUILD)
    claim = claim_factory(
        harness.clock.now(), resume=True, resume_commit=remote["checkpoint"], branch="unit/12"
    )
    fake = harness.control(claim)
    harness.run(harness.worker(fake, argv))
    names = json.loads(fake.outcomes[0].content)["env_names"]
    assert not [n for n in names if "RUN_STORE" in n.upper()]
    assert {r.url.host for r in fake.requests} == {"castline-control"}


def test_ac_001_4_resume_without_commit_is_not_built(  # AC-001.4
    harness: Any, remote: dict[str, str], claim_factory: Any
) -> None:
    argv = harness.script("head_build", HEAD_BUILD)
    claim = claim_factory(harness.clock.now(), resume=True, resume_commit=None)
    fake = harness.control(claim)
    assert harness.run(harness.worker(fake, argv)) == 1
    assert fake.outcomes == []


def test_ac_001_4_resume_commit_not_on_the_branch_is_not_built(  # AC-001.4
    harness: Any, remote: dict[str, str], claim_factory: Any
) -> None:
    argv = harness.script("head_build", HEAD_BUILD)
    claim = claim_factory(harness.clock.now(), resume=True, resume_commit="0" * 40)
    fake = harness.control(claim)
    assert harness.run(harness.worker(fake, argv)) == 1
    assert fake.outcomes == []


def test_ac_001_4_workspace_checkout_resume_asserts_head(  # AC-001.4
    harness: Any, remote: dict[str, str], claim_factory: Any
) -> None:
    from castline_worker.models import Claim
    from castline_worker.workspace import Workspace

    ws = Workspace(harness.worktree, harness.runtime)
    claim = Claim.model_validate(
        claim_factory(
            harness.clock.now(), resume=True, resume_commit=remote["checkpoint"], branch="unit/12"
        )
    )
    cwd = ws.checkout(claim)
    assert _git(Path(cwd), "rev-parse", "HEAD") == remote["checkpoint"]
    assert (Path(cwd) / "file.txt").read_text() == "checkpoint\n"


def test_ac_001_4_fresh_claim_without_remote_branch_starts_on_default_branch(  # AC-001.4
    harness: Any, remote: dict[str, str], claim_factory: Any
) -> None:
    from castline_worker.models import Claim
    from castline_worker.workspace import Workspace

    ws = Workspace(harness.worktree, harness.runtime)
    claim = Claim.model_validate(claim_factory(harness.clock.now(), branch="unit/new"))
    cwd = ws.checkout(claim)
    assert _git(Path(cwd), "rev-parse", "HEAD") == remote["main"]


def test_ac_001_4_fresh_claim_with_remote_branch_checks_it_out(  # AC-001.4
    harness: Any, remote: dict[str, str], claim_factory: Any
) -> None:
    from castline_worker.models import Claim
    from castline_worker.workspace import Workspace

    ws = Workspace(harness.worktree, harness.runtime)
    claim = Claim.model_validate(claim_factory(harness.clock.now(), branch="unit/12"))
    cwd = ws.checkout(claim)
    assert _git(Path(cwd), "rev-parse", "HEAD") == remote["later"]
