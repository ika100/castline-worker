"""AC-001.4: a resume claim is checked out at exactly resume_commit; nothing from the run store."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any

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


STDIN_BUILD = """
import json, sys
raw = sys.stdin.read()
open(sys.argv[1], "a").write("run\\n")
open(sys.argv[2], "w").write(raw)
print(json.dumps({"schema": 1, "outcome": "done",
                  "admission_value": json.loads(raw)["admission_value"]}))
"""


def test_ac_001_4_resume_claim_reaches_the_build_unchanged_and_runs_once(  # AC-001.4
    harness: Any, remote: dict[str, str], claim_factory: Any
) -> None:
    """The checkpoint (which steps are done) travels in the claim and the branch; the worker
    passes both on untouched and starts the build command exactly once. Skipping finished
    steps is the build command's job."""
    import json

    marker, stdin_copy = harness.tmp / "runs", harness.tmp / "stdin"
    argv = harness.script("stdin_build", STDIN_BUILD) + [str(marker), str(stdin_copy)]
    claim = claim_factory(
        harness.clock.now(), resume=True, resume_commit=remote["checkpoint"], branch="unit/12"
    )
    fake = harness.control(claim)
    assert harness.run(harness.worker(fake, argv)) == 0
    assert stdin_copy.read_bytes() == fake.claim_raw
    passed = json.loads(stdin_copy.read_bytes())
    assert passed["resume"] is True
    assert passed["resume_commit"] == remote["checkpoint"]
    assert marker.read_text().splitlines() == ["run"]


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
    from castline_worker.workspace import Workspace

    from castline_worker.models import Claim

    ws = Workspace(harness.worktree, harness.runtime)
    claim = Claim.model_validate(
        claim_factory(
            harness.clock.now(), resume=True, resume_commit=remote["checkpoint"], branch="unit/12"
        )
    )
    cwd = ws.checkout(claim)
    assert _git(Path(cwd), "rev-parse", "HEAD") == remote["checkpoint"]
    assert (Path(cwd) / "file.txt").read_text() == "checkpoint\n"


def test_design_fresh_claim_without_remote_branch_starts_on_default_branch(
    harness: Any, remote: dict[str, str], claim_factory: Any
) -> None:
    from castline_worker.workspace import Workspace

    from castline_worker.models import Claim

    ws = Workspace(harness.worktree, harness.runtime)
    claim = Claim.model_validate(claim_factory(harness.clock.now(), branch="unit/new"))
    cwd = ws.checkout(claim)
    assert _git(Path(cwd), "rev-parse", "HEAD") == remote["main"]


def test_design_fresh_claim_with_remote_branch_checks_it_out(
    harness: Any, remote: dict[str, str], claim_factory: Any
) -> None:
    from castline_worker.workspace import Workspace

    from castline_worker.models import Claim

    ws = Workspace(harness.worktree, harness.runtime)
    claim = Claim.model_validate(claim_factory(harness.clock.now(), branch="unit/12"))
    cwd = ws.checkout(claim)
    assert _git(Path(cwd), "rev-parse", "HEAD") == remote["later"]
