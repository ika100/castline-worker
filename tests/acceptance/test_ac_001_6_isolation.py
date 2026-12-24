"""AC-001.6: non-root, no service-account token, no forbidden credentials, wiped worktree."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
SECRET = "s3cret-value-9f2"

FORBIDDEN_NAMES = [
    "KUBECONFIG",
    "GH_TOKEN",
    "GITHUB_TOKEN",
    "GITHUB_APP_PRIVATE_KEY",
    "CASTLINE_GITHUB_APP_KEY",
    "KUBE_TOKEN",
    "CASTLINE_RUN_STORE_URL",
    "SDLC_RUN_STORE",
    "CASTLINE_NOTIFY_CHANNEL",
    "NOTIFICATION_TOKEN",
    "ALERT_WEBHOOK_URL",
    "SLACK_BOT_TOKEN",
    "SMTP_PASSWORD",
    "AWS_SECRET_ACCESS_KEY",
]

MARKER_BUILD = """
import sys
open(sys.argv[1], "w").write("built")
print("{}")
"""


def _violations(env: dict[str, str], uid: int, sa_dir: Path) -> list[str]:
    from castline_worker import isolation

    return isolation.violations(env, uid, sa_dir)


def test_ac_001_6_clean_environment_has_no_violation(tmp_path: Path) -> None:  # AC-001.6
    env = {"PATH": "/usr/bin", "HTTPS_PROXY": "http://p:3128", "CLAUDE_CODE_OAUTH_TOKEN": "x"}
    assert _violations(env, 10001, tmp_path / "absent") == []


def test_ac_001_6_root_is_a_violation(tmp_path: Path) -> None:  # AC-001.6
    found = _violations({}, 0, tmp_path / "absent")
    assert len(found) == 1


def test_ac_001_6_service_account_token_dir_is_a_violation(tmp_path: Path) -> None:  # AC-001.6
    sa = tmp_path / "serviceaccount"
    sa.mkdir()
    (sa / "token").write_text(SECRET)
    found = _violations({}, 10001, sa)
    assert len(found) == 1
    assert SECRET not in " ".join(found)


@pytest.mark.parametrize("name", FORBIDDEN_NAMES)
def test_ac_001_6_forbidden_credential_variable_is_a_violation(  # AC-001.6
    tmp_path: Path, name: str
) -> None:
    found = _violations({name: SECRET}, 10001, tmp_path / "absent")
    assert any(name in line for line in found)  # named
    assert SECRET not in " ".join(found)  # never the value


def test_ac_001_6_violations_are_all_listed(tmp_path: Path) -> None:  # AC-001.6
    sa = tmp_path / "sa"
    sa.mkdir()
    found = _violations({"GH_TOKEN": SECRET, "KUBECONFIG": SECRET}, 0, sa)
    text = "\n".join(found)
    assert "GH_TOKEN" in text
    assert "KUBECONFIG" in text
    assert len(found) >= 4  # root, the service-account directory and both variables
    assert SECRET not in text


@pytest.mark.parametrize("name", ["GH_TOKEN", "AWS_ACCESS_KEY_ID", "SLACK_WEBHOOK"])
def test_ac_001_6_worker_with_violation_exits_before_any_call(  # AC-001.6
    harness: Any, outcome_build: list[str], name: str
) -> None:
    harness.monkeypatch.setenv(name, SECRET)
    fake = harness.control()
    assert harness.run(harness.worker(fake, outcome_build)) == 1
    assert fake.claims == []


def test_ac_001_6_worktree_wiped_before_claim_and_before_exit(  # AC-001.6
    harness: Any, outcome_build: list[str]
) -> None:
    (harness.worktree / "left-over.txt").write_text("from an earlier unit")
    (harness.runtime / "gh-token").write_text("old-token")
    fake = harness.control()
    seen: list[tuple[list[str], list[str]]] = []

    def hook(request: Any) -> None:
        if request.url.path == "/v1/slots/claim":
            seen.append(
                (
                    [p.name for p in harness.worktree.iterdir()],
                    [p.name for p in harness.runtime.iterdir()],
                )
            )

    fake.hook = hook
    assert harness.run(harness.worker(fake, outcome_build)) == 0
    assert seen[0] == ([], [])  # wiped before it claims
    assert list(harness.worktree.iterdir()) == []  # and before it exits
    assert list(harness.runtime.iterdir()) == []


def test_ac_001_6_worktree_wiped_on_a_failed_exit_too(  # AC-001.6
    harness: Any, claim_factory: Any
) -> None:
    marker = harness.tmp / "m"
    fake = harness.control(claim_factory(harness.clock.now(), issue_sha="0" * 64))
    harness.run(harness.worker(fake, harness.script("b", MARKER_BUILD) + [str(marker)]))
    assert list(harness.worktree.iterdir()) == []
    assert list(harness.runtime.iterdir()) == []


def test_ac_001_6_workspace_wipe_is_complete_and_idempotent(harness: Any) -> None:  # AC-001.6
    from castline_worker.workspace import Workspace

    outside = harness.tmp / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep")
    (harness.worktree / "sub").mkdir()
    (harness.worktree / "sub" / "f").write_text("x")
    (harness.worktree / "link").symlink_to(outside)
    (harness.runtime / "gh").mkdir()
    (harness.runtime / "gh" / "hosts.yml").write_text("x")
    ws = Workspace(harness.worktree, harness.runtime)
    ws.wipe()
    ws.wipe()
    assert list(harness.worktree.iterdir()) == []
    assert list(harness.runtime.iterdir()) == []
    assert (outside / "keep.txt").read_text() == "keep"  # no symlink followed out


def test_ac_001_6_build_env_is_the_allowlist_only(harness: Any) -> None:  # AC-001.6
    from castline_worker.workspace import Workspace

    harness.monkeypatch.setenv("SOME_OTHER_SECRET", SECRET)
    harness.monkeypatch.setenv("GH_TOKEN", SECRET)
    env = Workspace(harness.worktree, harness.runtime).build_env(harness.settings())
    allowed = {
        "PATH",
        "LANG",
        "HOME",
        "HTTPS_PROXY",
        "HTTP_PROXY",
        "NO_PROXY",
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC",
        "CLAUDE_CODE_OAUTH_TOKEN",
        "GH_CONFIG_DIR",
        "GIT_CONFIG_GLOBAL",
        "GIT_TERMINAL_PROMPT",
    }
    assert set(env) <= allowed
    assert "CASTLINE_WORKER_AUTH" not in env
    assert SECRET not in env.values()
    assert env["HOME"].startswith(str(harness.runtime))


def _dockerfile_lines() -> list[str]:
    text = re.sub(r"\\\n", " ", (ROOT / "Dockerfile").read_text())
    return [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.startswith("#")]


def test_ac_001_6_image_runs_as_uid_10001_and_never_root_afterwards() -> None:  # AC-001.6
    users = [ln for ln in _dockerfile_lines() if ln.upper().startswith("USER ")]
    assert users, "the image sets a user"
    assert users[-1].split()[1].split(":")[0] == "10001"
    # the last stage never switches back to root after setting uid 10001
    final = users[-1]
    index = _dockerfile_lines().index(final)
    later = _dockerfile_lines()[index:]
    assert not [ln for ln in later if re.match(r"USER\s+(root|0)\b", ln, re.I)]
    from_lines = [i for i, ln in enumerate(_dockerfile_lines()) if ln.upper().startswith("FROM ")]
    assert index > from_lines[-1], "USER is set in the final stage"


def test_ac_001_6_image_does_not_bake_credentials_or_service_account() -> None:  # AC-001.6
    text = (ROOT / "Dockerfile").read_text()
    assert "serviceaccount" not in text
    assert not re.search(r"^\s*ENV\s+.*(TOKEN|SECRET|PASSWORD|KUBECONFIG)=", text, re.M)
