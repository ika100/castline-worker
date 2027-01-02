"""Workspace: wipe, token files, checkout against a local bare remote, build env."""

from __future__ import annotations

import os
import subprocess  # noqa: S404
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from castline_worker.config import Settings
from castline_worker.models import Claim, ItemToken
from castline_worker.workspace import CheckoutMismatch, Workspace

GIT_ENV = {
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.com",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.com",
}


def git(cwd: Path, *args: str) -> str:
    out = subprocess.run(  # noqa: S603
        ["git", *args],  # noqa: S607
        cwd=cwd,
        env={**os.environ, **GIT_ENV},
        check=True,
        capture_output=True,
        text=True,
    )
    return out.stdout.strip()


@pytest.fixture()
def remote(tmp_path: Path) -> dict[str, str]:
    seed = tmp_path / "seed"
    seed.mkdir()
    git(seed, "init", "-q", "-b", "main")
    (seed / "f.txt").write_text("main\n")
    git(seed, "add", ".")
    git(seed, "commit", "-q", "-m", "main")
    git(seed, "checkout", "-q", "-b", "unit/1")
    (seed / "f.txt").write_text("one\n")
    git(seed, "commit", "-q", "-am", "one")
    one = git(seed, "rev-parse", "HEAD")
    (seed / "f.txt").write_text("two\n")
    git(seed, "commit", "-q", "-am", "two")
    two = git(seed, "rev-parse", "HEAD")
    main = git(seed, "rev-parse", "main")
    git(seed, "checkout", "-q", "-b", "other", "main")
    (seed / "f.txt").write_text("other\n")
    git(seed, "commit", "-q", "-am", "other")
    other = git(seed, "rev-parse", "HEAD")
    bare = tmp_path / "bare.git"
    git(tmp_path, "clone", "-q", "--bare", str(seed), str(bare))
    return {"url": f"file://{bare}", "one": one, "two": two, "main": main, "other": other}


def make_ws(tmp_path: Path, url: str = "file:///nowhere") -> Workspace:
    wt, rt = tmp_path / "wt", tmp_path / "rt"
    wt.mkdir()
    rt.mkdir()
    return Workspace(wt, rt, clone_url=url)


def make_claim(**over: object) -> Claim:
    doc: dict[str, object] = {
        "schema": 1,
        "claim_id": "c1",
        "item": "i1",
        "repo": "owner/repo",
        "branch": "unit/new",
        "admission_value": "adm",
        "lease_expires_at": datetime.now(UTC) + timedelta(hours=1),
        **over,
    }
    return Claim.model_validate(doc)


def settings(monkeypatch: pytest.MonkeyPatch, **env: str) -> Settings:
    for k, v in {
        "CASTLINE_CONTROL_URL": "http://c",
        "CASTLINE_WORKER_AUTH": "auth-secret",
        "HOSTNAME": "w1",
        "HTTPS_PROXY": "http://proxy:3128",
        "NO_PROXY": "local",
        "CLAUDE_CODE_OAUTH_TOKEN": "oauth-secret",
        "CASTLINE_CLAUDE_AUTH": "subscription",
        **env,
    }.items():
        monkeypatch.setenv(k, v)
    return Settings()  # type: ignore[call-arg]


def test_wipe_missing_dirs_and_symlinks(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep").write_text("k")
    ws = Workspace(tmp_path / "wt", tmp_path / "rt")
    ws.wipe()  # missing dirs
    (ws.worktree / "a" / "b").mkdir(parents=True)
    (ws.worktree / "a" / "b" / "f").write_text("x")
    (ws.worktree / "a" / "link").symlink_to(outside)
    (ws.worktree / "dead").symlink_to(tmp_path / "nothing")
    ws.wipe()
    assert list(ws.worktree.iterdir()) == []
    assert (outside / "keep").read_text() == "k"


def test_wipe_replaces_a_root_that_is_a_symlink(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep").write_text("k")
    (tmp_path / "wt").symlink_to(outside)
    ws = Workspace(tmp_path / "wt", tmp_path / "rt")
    ws.wipe()
    assert (outside / "keep").read_text() == "k"
    assert not ws.worktree.is_symlink()


def test_write_token_files_are_private_and_replaced(tmp_path: Path) -> None:
    ws = make_ws(tmp_path)
    exp = datetime.now(UTC) + timedelta(hours=1)
    for tok in ("t-1", "t-2"):
        ws.write_token(ItemToken(token=tok, expires_at=exp, repos=[], permissions={}))
    assert ws.token_file.read_text().strip() == "t-2"
    assert "t-2" in (ws.gh_dir / "hosts.yml").read_text()
    for p in (ws.token_file, ws.gh_dir / "hosts.yml", ws.gitconfig):
        assert p.stat().st_mode & 0o777 == 0o600
    assert not list(ws.runtime.rglob("*.tmp"))


def test_gitconfig_helper_returns_token(tmp_path: Path) -> None:
    ws = make_ws(tmp_path)
    exp = datetime.now(UTC) + timedelta(hours=1)
    ws.write_token(ItemToken(token="tok-x", expires_at=exp, repos=[], permissions={}))
    out = subprocess.run(  # noqa: S603
        ["git", "credential", "fill"],  # noqa: S607
        input="protocol=https\nhost=github.com\n\n",
        env={
            **os.environ,
            "GIT_CONFIG_GLOBAL": str(ws.gitconfig),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_TERMINAL_PROMPT": "0",
        },
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    ).stdout
    assert "password=tok-x" in out


def test_checkout_fresh_without_remote_branch_uses_default(
    tmp_path: Path, remote: dict[str, str]
) -> None:
    ws = make_ws(tmp_path, remote["url"])
    cwd = ws.checkout(make_claim(branch="unit/new"))
    assert git(cwd, "rev-parse", "HEAD") == remote["main"]


def test_checkout_fresh_with_remote_branch(tmp_path: Path, remote: dict[str, str]) -> None:
    ws = make_ws(tmp_path, remote["url"])
    cwd = ws.checkout(make_claim(branch="unit/1"))
    assert git(cwd, "rev-parse", "HEAD") == remote["two"]
    assert git(cwd, "branch", "--show-current") == "unit/1"


def test_checkout_resume_pins_commit(tmp_path: Path, remote: dict[str, str]) -> None:
    ws = make_ws(tmp_path, remote["url"])
    cwd = ws.checkout(make_claim(branch="unit/1", resume=True, resume_commit=remote["one"]))
    assert git(cwd, "rev-parse", "HEAD") == remote["one"]


@pytest.mark.parametrize("commit", ["0" * 40, None])
def test_checkout_resume_mismatch(
    tmp_path: Path, remote: dict[str, str], commit: str | None
) -> None:
    ws = make_ws(tmp_path, remote["url"])
    with pytest.raises(CheckoutMismatch):
        ws.checkout(make_claim(branch="unit/1", resume=True, resume_commit=commit))


def test_checkout_resume_commit_off_branch(tmp_path: Path, remote: dict[str, str]) -> None:
    ws = make_ws(tmp_path, remote["url"])
    with pytest.raises(CheckoutMismatch):
        ws.checkout(make_claim(branch="unit/1", resume=True, resume_commit=remote["other"]))


def test_default_clone_url_is_github(tmp_path: Path) -> None:
    ws = Workspace(tmp_path / "wt", tmp_path / "rt")
    assert ws._url("owner/repo") == "https://github.com/owner/repo.git"


def test_build_env_is_the_allowlist(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    s = settings(monkeypatch)
    monkeypatch.setenv("GH_TOKEN", "x")
    monkeypatch.setenv("OTHER_SECRET", "y")
    env = make_ws(tmp_path).build_env(s)
    assert set(env) == {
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
    assert env["HOME"].startswith(str(tmp_path / "rt"))
    assert env["HTTP_PROXY"] == env["HTTPS_PROXY"] == "http://proxy:3128"
    assert "auth-secret" not in env.values()


def test_build_env_holds_devbox_at_the_images_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    s = settings(monkeypatch)
    ws = make_ws(tmp_path)
    monkeypatch.delenv("DEVBOX_USE_VERSION", raising=False)
    assert "DEVBOX_USE_VERSION" not in ws.build_env(s)
    monkeypatch.setenv("DEVBOX_USE_VERSION", "0.23.2")
    assert ws.build_env(s)["DEVBOX_USE_VERSION"] == "0.23.2"


def test_build_env_api_key_mode(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    s = settings(monkeypatch, CASTLINE_CLAUDE_AUTH="api-key", ANTHROPIC_API_KEY="key")
    env = make_ws(tmp_path).build_env(s)
    assert env["ANTHROPIC_API_KEY"] == "key"
    assert "CLAUDE_CODE_OAUTH_TOKEN" not in env


def test_build_env_carries_the_claims_item_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    s = settings(monkeypatch)
    monkeypatch.setenv("GITHUB_TOKEN", "inherited")
    env = make_ws(tmp_path).build_env(s, "item-token")
    assert env["GH_TOKEN"] == "item-token"
    assert "GITHUB_TOKEN" not in env


def test_build_home_links_the_image_plugins(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    image = tmp_path / "image-claude"
    (image / "plugins" / "cache").mkdir(parents=True)
    (image / "settings.json").write_text('{"enabledPlugins": {"component@sdlc-foundry": true}}')
    ws = Workspace(tmp_path / "wt", tmp_path / "rt", image_claude_dir=image)
    env = ws.build_env(settings(monkeypatch))
    claude = Path(env["HOME"]) / ".claude"
    assert (claude / "plugins").resolve() == (image / "plugins").resolve()
    assert "component@sdlc-foundry" in (claude / "settings.json").read_text()
    ws.build_env(settings(monkeypatch))  # a second build in the same life keeps the link


def test_build_home_may_read_the_plugins_where_the_image_has_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json

    image = tmp_path / "image-claude"
    (image / "plugins").mkdir(parents=True)
    (image / "settings.json").write_text(
        '{"enabledPlugins": {"component@sdlc-foundry": true}, "permissions": {"allow": ["X"]}}'
    )
    ws = Workspace(tmp_path / "wt", tmp_path / "rt", image_claude_dir=image)
    for _ in range(2):  # a second build in the same life does not add the rules twice
        env = ws.build_env(settings(monkeypatch))
    doc = json.loads((Path(env["HOME"]) / ".claude" / "settings.json").read_text())
    assert doc["enabledPlugins"] == {"component@sdlc-foundry": True}
    assert doc["permissions"] == {
        "allow": ["X", "Read(//app/sdlc-foundry/plugins/**)", "Read(//app/.claude/plugins/**)"]
    }


def test_build_home_without_image_plugins(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ws = Workspace(tmp_path / "wt", tmp_path / "rt", image_claude_dir=tmp_path / "none")
    env = ws.build_env(settings(monkeypatch))
    assert not (Path(env["HOME"]) / ".claude").is_dir()


def test_build_home_trusts_the_runtime_dir_and_worktree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json

    ws = Workspace(tmp_path / "wt", tmp_path / "rt", image_claude_dir=tmp_path / "none")
    env = ws.build_env(settings(monkeypatch))
    doc = json.loads((Path(env["HOME"]) / ".claude.json").read_text())
    for path in (tmp_path / "rt", tmp_path / "wt"):
        assert doc["projects"][str(path)]["hasTrustDialogAccepted"] is True
