"""The worker's disk and the build's environment: wipe, checkout, token files, build env."""

from __future__ import annotations

import json
import os
import shlex
import subprocess  # noqa: S404  # nosec B404 - fixed argv, no shell
from collections.abc import Callable
from pathlib import Path

from castline_worker import nix_seed
from castline_worker.config import Settings
from castline_worker.models import Claim, ItemToken
from castline_worker.trees import remove_tree_contents

DEFAULT_CLONE_URL = "https://github.com/{repo}.git"
_GIT_TIMEOUT_S = 600
# Variables git must never see: the worker's own bearer and any token that could outrank the files.
_GIT_DROP = frozenset({"CASTLINE_WORKER_AUTH", "GH_TOKEN", "GITHUB_TOKEN"})


class CheckoutError(RuntimeError):
    """The checkout could not be made; the unit is not built."""


class CheckoutMismatch(CheckoutError):  # noqa: N818 (name fixed by the plan)
    """A resume claim's commit is not what the branch checkout produced."""


# The sdlc-foundry plugins the image installed (docker/install-sdlc-foundry.sh, HOME=/app).
# The build runs with HOME in the runtime dir, so its ~/.claude links them; without them
# no slash command exists.
IMAGE_CLAUDE_DIR = Path("/app/.claude")
# The commands tell the session to read reference files of their plugin, by the plugin's real path:
# the image installs the plugins in place from this checkout, which a line repo's rule
# `Read(~/.claude/plugins/**)` does not cover. Read only, and nothing else of the image.
PLUGIN_READ_DIRS = (Path("/app/sdlc-foundry/plugins"), IMAGE_CLAUDE_DIR / "plugins")


class Workspace:
    """Worktree and runtime directories of one worker, plus the git and build seams."""

    def __init__(
        self,
        worktree: Path,
        runtime: Path,
        clone_url: str | Callable[[str], str] = DEFAULT_CLONE_URL,
        image_claude_dir: Path = IMAGE_CLAUDE_DIR,
    ) -> None:
        self.worktree = Path(worktree)
        self.runtime = Path(runtime)
        self._clone_url = clone_url
        self._image_claude_dir = Path(image_claude_dir)

    # -- paths -------------------------------------------------------------------------------
    @property
    def gh_dir(self) -> Path:
        return self.runtime / "gh"

    @property
    def token_file(self) -> Path:
        return self.runtime / "gh-token"

    @property
    def gitconfig(self) -> Path:
        return self.runtime / "gitconfig"

    @property
    def home(self) -> Path:
        return self.runtime / "home"

    # -- wipe --------------------------------------------------------------------------------
    def wipe(self) -> None:
        """Empty both directories; idempotent, survives missing dirs, never follows a symlink."""
        for root in (self.worktree, self.runtime):
            if root.is_symlink():
                root.unlink()
            elif root.is_dir():
                remove_tree_contents(root)
                continue
            elif root.exists():
                root.unlink()
            root.mkdir(parents=True, exist_ok=True)

    # -- token files -------------------------------------------------------------------------
    @staticmethod
    def _write_private(path: Path, text: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        tmp = path.with_name(f".{path.name}.tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(fd, "w") as fh:
                fh.write(text)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
        tmp.chmod(0o600)
        tmp.replace(path)

    def _write_gitconfig(self) -> None:
        helper = (
            '!f() { test "$1" = get || exit 0; echo username=x-access-token; '
            f'echo "password=$(cat {shlex.quote(str(self.token_file))} 2>/dev/null)"; }}; f'
        )
        text = (
            "[credential]\n\thelper = "
            + '"'
            + helper.replace("\\", "\\\\").replace('"', '\\"')
            + '"\n'
        )
        self._write_private(self.gitconfig, text)

    def write_token(self, token: ItemToken) -> None:
        """Replace gh/hosts.yml and gh-token atomically (0600); tools re-read them per call."""
        value = token.token
        self._write_private(self.token_file, value + "\n")
        hosts = f"github.com:\n  oauth_token: {value}\n  git_protocol: https\n"
        self._write_private(self.gh_dir / "hosts.yml", hosts)
        self._write_gitconfig()

    # -- checkout ----------------------------------------------------------------------------
    def _git_env(self) -> dict[str, str]:
        env = {k: v for k, v in os.environ.items() if k not in _GIT_DROP}
        proxy = env.get("HTTPS_PROXY") or env.get("https_proxy")
        if proxy:
            for name in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"):
                env[name] = proxy
        env["GIT_CONFIG_GLOBAL"] = str(self.gitconfig)
        env["GIT_TERMINAL_PROMPT"] = "0"
        env["HOME"] = str(self.home)
        return env

    def _git(self, *args: str, cwd: Path) -> str:
        try:
            done = subprocess.run(  # noqa: S603  # nosec B603 B607 - fixed git argv, no shell, git from the image
                ["git", *args],  # noqa: S607
                cwd=cwd,
                env=self._git_env(),
                capture_output=True,
                text=True,
                check=False,
                timeout=_GIT_TIMEOUT_S,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise CheckoutError(f"git {args[0]} failed: {type(exc).__name__}") from exc
        if done.returncode != 0:
            tail = done.stderr.strip().splitlines()[-1:] or [""]
            raise CheckoutError(f"git {args[0]} exited {done.returncode}: {tail[0]}")
        return done.stdout.strip()

    def _url(self, repo: str) -> str:
        if callable(self._clone_url):
            return self._clone_url(repo)
        return self._clone_url.format(repo=repo)

    def checkout(self, claim: Claim) -> Path:
        """Clone the repo into the worktree and check out the branch; return the worktree."""
        self.worktree.mkdir(parents=True, exist_ok=True)
        self.home.mkdir(parents=True, exist_ok=True)
        self._write_gitconfig()
        url = self._url(claim.repo)
        self._git("clone", "--no-tags", url, str(self.worktree), cwd=self.worktree)
        if claim.resume:
            self._resume(claim)
        else:
            self._fresh(claim)
        return self.worktree

    def _fresh(self, claim: Claim) -> None:
        remote_ref = f"refs/remotes/origin/{claim.branch}"
        try:
            self._git("rev-parse", "--verify", "--quiet", remote_ref, cwd=self.worktree)
        except CheckoutError:
            self._default_branch()
            return
        self._git("checkout", "-q", "-B", claim.branch, remote_ref, cwd=self.worktree)

    def _default_branch(self) -> None:
        """No unit branch yet: start from `main` when the remote has it, else the clone's HEAD."""
        main_ref = "refs/remotes/origin/main"
        try:
            self._git("rev-parse", "--verify", "--quiet", main_ref, cwd=self.worktree)
        except CheckoutError:
            return
        self._git("checkout", "-q", "-B", "main", main_ref, cwd=self.worktree)

    def _resume(self, claim: Claim) -> None:
        commit = claim.resume_commit
        if not commit:
            raise CheckoutMismatch("resume claim without resume_commit")
        try:
            self._git("fetch", "--no-tags", "origin", claim.branch, cwd=self.worktree)
            self._git("merge-base", "--is-ancestor", commit, "FETCH_HEAD", cwd=self.worktree)
            self._git("checkout", "-q", "-B", claim.branch, commit, cwd=self.worktree)
        except CheckoutError as exc:
            raise CheckoutMismatch(f"resume commit not on branch: {exc}") from exc
        head = self._git("rev-parse", "HEAD", cwd=self.worktree)
        if head != commit:
            raise CheckoutMismatch(f"HEAD {head} is not the resume commit {commit}")

    # -- build environment -------------------------------------------------------------------
    def _trust_build_dirs(self) -> None:
        """Mark the runtime dir and the worktree as trusted in the build's ~/.claude.json, so claude
        applies the repo's allowlist. `foundry.run_build` adds the clone the session runs in."""
        trusted = {"hasTrustDialogAccepted": True}
        doc = {
            "projects": {str(self.runtime): dict(trusted), str(self.worktree): dict(trusted)},
        }
        (self.home / ".claude.json").write_text(json.dumps(doc))

    def _link_plugins(self) -> None:
        """Give the build's ~/.claude the image's plugins (read-only link) and its settings, with
        the permission to read the plugins' files where they really are."""
        source = self._image_claude_dir
        if not (source / "plugins").is_dir():
            return
        claude = self.home / ".claude"
        claude.mkdir(parents=True, exist_ok=True)
        link = claude / "plugins"
        if not link.is_symlink():
            link.symlink_to(source / "plugins", target_is_directory=True)
        settings_file = source / "settings.json"
        doc = json.loads(settings_file.read_text()) if settings_file.is_file() else {}
        allow = doc.setdefault("permissions", {}).setdefault("allow", [])
        allow += [f"Read(/{path}/**)" for path in PLUGIN_READ_DIRS]  # `//` marks an absolute path
        (claude / "settings.json").write_text(json.dumps(doc))

    def build_env(self, settings: Settings, gh_token: str | None = None) -> dict[str, str]:
        """Exactly the allowlist of design.md; nothing is inherited outside it.

        `gh_token` is the claim's item token at build start: sdlc-foundry 6.0.0's build command
        reads GitHub only from GH_TOKEN (AC-001.11). Fresh tokens still go to the token files.
        """
        self.home.mkdir(parents=True, exist_ok=True)
        self._link_plugins()
        self._trust_build_dirs()
        nix_seed.copy_home_cache(self.home)
        env = {
            "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
            "LANG": os.environ.get("LANG", "C.UTF-8"),
            "HOME": str(self.home),
            "HTTPS_PROXY": settings.https_proxy,
            "HTTP_PROXY": settings.https_proxy,
            "NO_PROXY": settings.no_proxy,
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
            "GH_CONFIG_DIR": str(self.gh_dir),
            "GIT_CONFIG_GLOBAL": str(self.gitconfig),
            "GIT_TERMINAL_PROMPT": "0",
        }
        credential = settings.claude_credential()
        if credential is not None and credential.get_secret_value():
            name = (
                "ANTHROPIC_API_KEY"
                if settings.claude_auth_mode == "api-key"
                else ("CLAUDE_CODE_OAUTH_TOKEN")
            )
            env[name] = credential.get_secret_value()
        devbox_version = os.environ.get("DEVBOX_USE_VERSION")
        if devbox_version:  # set by the image: devbox stays at the version the image checked
            env["DEVBOX_USE_VERSION"] = devbox_version
        if gh_token:
            env["GH_TOKEN"] = gh_token
        return env
