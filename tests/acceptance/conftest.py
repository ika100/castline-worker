"""Fixtures for the acceptance tests of spec 001: fake control, fake clock, fake build commands."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

CONTROL_URL = "http://castline-control"
WORKER_AUTH = "worker-auth-secret-value"
ADMISSION = "admission-secret-value"
OAUTH = "oauth-secret-token"
BASE = datetime(2026, 12, 24, 12, 0, 0, tzinfo=UTC)


class Exited(BaseException):
    """Raised by the fake `exit` so that Worker.run() ends like a process exit."""

    def __init__(self, code: int) -> None:
        super().__init__(code)
        self.code = code


class FakeClock:
    """A clock that moves only when a test says so."""

    def __init__(self, start: datetime = BASE) -> None:
        self._now = start
        self._lock = threading.Lock()

    def now(self) -> datetime:
        with self._lock:
            return self._now

    def advance(self, seconds: float) -> None:
        with self._lock:
            self._now += timedelta(seconds=seconds)


class SpeedClock:
    """A clock that runs `speed` times faster than the wall clock."""

    def __init__(self, speed: float = 100.0) -> None:
        self._start = time.monotonic()
        self._base = datetime.now(UTC)
        self._speed = speed

    def now(self) -> datetime:
        return self._base + timedelta(seconds=(time.monotonic() - self._start) * self._speed)


def make_claim(
    clock_now: datetime = BASE,
    *,
    lease_minutes: float = 180,
    resume: bool = False,
    resume_commit: str | None = None,
    branch: str = "unit/12",
    issue_text: str | None = "Please add a frobnicator.\n",
    issue_sha: str | None = None,
) -> dict[str, Any]:
    import hashlib

    doc: dict[str, Any] = {
        "schema": 1,
        "claim_id": "claim-1",
        "item": "#12",
        "repo": "owner/repo",
        "branch": branch,
        "admission_value": ADMISSION,
        "lease_expires_at": (clock_now + timedelta(minutes=lease_minutes)).isoformat(),
        "resume": resume,
        "resume_commit": resume_commit,
    }
    if issue_text is not None:
        # spec 265 claim_docs: the frozen title and body, sha256 of `title + "\n" + body`
        sha = issue_sha or hashlib.sha256(("Issue\n" + issue_text).encode("utf-8")).hexdigest()
        doc["issue"] = {"number": 12, "title": "Issue", "body": issue_text, "sha256": sha}
    return doc


class FakeControl:
    """A stand-in for castline-control behind httpx.MockTransport; records every request."""

    def __init__(self, claim_doc: dict[str, Any] | None, clock: Any) -> None:
        self.claim_doc = claim_doc
        self.claim_raw = json.dumps(claim_doc).encode() if claim_doc is not None else b""
        self.clock = clock
        self.requests: list[httpx.Request] = []
        self.claim_answers: list[httpx.Response] = []  # popped first, then the default
        self.claim_default = "claim"  # "claim" or "204"
        self.claim_reason = "none ready"
        self.token_answers: list[httpx.Response] = []
        self.token_lifetime = timedelta(hours=1)
        self.tokens_issued = 0
        self.outcome_answers: list[httpx.Response] = []
        self.hook: Callable[[httpx.Request], None] | None = None

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.hook:
            self.hook(request)
        path = request.url.path
        if path == "/v1/slots/claim":
            if self.claim_answers:
                return self.claim_answers.pop(0)
            if self.claim_default == "204":
                return httpx.Response(204, headers={"X-Castline-Reason": self.claim_reason})
            return httpx.Response(
                200, content=self.claim_raw, headers={"content-type": "application/json"}
            )
        if path.endswith("/token"):
            if self.token_answers:
                return self.token_answers.pop(0)
            self.tokens_issued += 1
            expires = self.clock.now() + self.token_lifetime
            return httpx.Response(
                201,
                json={
                    "token": f"item-token-{self.tokens_issued}",
                    "expires_at": expires.isoformat(),
                    "repos": ["owner/repo"],
                    "permissions": {
                        "contents": "write",
                        "pull_requests": "write",
                        "actions": "write",
                        "checks": "read",
                        "statuses": "read",
                        "metadata": "read",
                    },
                },
            )
        if path.endswith("/outcome"):
            if self.outcome_answers:
                return self.outcome_answers.pop(0)
            return httpx.Response(200, json={"result": "reported"})
        if path.endswith("/checks"):
            return httpx.Response(204)
        return httpx.Response(404, json={"detail": {"code": "unknown", "message": "no"}})

    def of(self, suffix: str) -> list[httpx.Request]:
        return [r for r in self.requests if r.url.path.endswith(suffix)]

    @property
    def claims(self) -> list[httpx.Request]:
        return self.of("/v1/slots/claim")

    @property
    def tokens(self) -> list[httpx.Request]:
        return self.of("/token")

    @property
    def outcomes(self) -> list[httpx.Request]:
        return self.of("/outcome")

    @property
    def checks(self) -> list[httpx.Request]:
        return self.of("/checks")


class Harness:
    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.tmp = tmp_path
        self.worktree = tmp_path / "worktree"
        self.runtime = tmp_path / "runtime"
        self.worktree.mkdir()
        self.runtime.mkdir()
        self.version_file = tmp_path / "sdlc-foundry.version"
        self.version_file.write_text("v9.9.9\n")
        self.clock: Any = FakeClock()
        self.sleeps: list[float] = []
        self.sleep_stop_after: int | None = None
        self.advance_on: set[float] = set()
        self.exit_codes: list[int] = []
        self.monkeypatch = monkeypatch
        for name in list(os.environ):
            if name in {
                "KUBECONFIG",
                "GH_TOKEN",
                "GITHUB_TOKEN",
                "GITHUB_APP_PRIVATE_KEY",
                "CASTLINE_GITHUB_APP_KEY",
                "KUBE_TOKEN",
            } or name.startswith(("SLACK_", "SMTP_", "AWS_")):
                monkeypatch.delenv(name)
        for key, value in {
            "CASTLINE_CONTROL_URL": CONTROL_URL,
            "CASTLINE_WORKER_AUTH": WORKER_AUTH,
            "HOSTNAME": "worker-pod-0",
            "HTTPS_PROXY": "http://127.0.0.1:9",
            "NO_PROXY": "castline-control,localhost,127.0.0.1",
            "CASTLINE_CLAUDE_AUTH": "subscription",
            "CLAUDE_CODE_OAUTH_TOKEN": OAUTH,
            "CASTLINE_WORKTREE_DIR": str(self.worktree),
            "CASTLINE_RUNTIME_DIR": str(self.runtime),
            "CASTLINE_SDLC_FOUNDRY_VERSION_FILE": str(self.version_file),
        }.items():
            monkeypatch.setenv(key, value)
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
        monkeypatch.delenv("CASTLINE_CLAUDE_CREDENTIAL_EXPIRES_AT", raising=False)

    def use_speed_clock(self, speed: float = 100.0) -> None:
        self.clock = SpeedClock(speed)

    def settings(self) -> Any:
        from castline_worker.config import Settings

        return Settings()

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        if seconds in self.advance_on and hasattr(self.clock, "advance"):
            self.clock.advance(seconds)
        time.sleep(0.01)
        if (
            self.sleep_stop_after is not None
            and threading.current_thread() is threading.main_thread()
            and len([s for s in self.sleeps if s in (15, 15.0)]) >= self.sleep_stop_after
        ):
            raise Exited(99)

    def exit(self, code: int) -> None:
        self.exit_codes.append(code)
        raise Exited(code)

    def script(self, name: str, source: str) -> list[str]:
        path = self.tmp / f"{name}.py"
        path.write_text(source)
        return [sys.executable, str(path)]

    def control(self, claim_doc: dict[str, Any] | None = None) -> FakeControl:
        if claim_doc is None:
            claim_doc = make_claim(self.clock.now())
        return FakeControl(claim_doc, self.clock)

    def client(self, fake: FakeControl) -> Any:
        from castline_worker.control import ControlClient

        return ControlClient(
            CONTROL_URL,
            WORKER_AUTH,
            "worker-pod-0",
            transport=httpx.MockTransport(fake.handler),
        )

    def worker(self, fake: FakeControl, argv: list[str], workspace: Any = None) -> Any:
        from castline_worker.worker import Worker
        from castline_worker.workspace import Workspace

        return Worker(
            settings=self.settings(),
            control=self.client(fake),
            workspace=workspace or Workspace(self.worktree, self.runtime),
            clock=self.clock,
            sleep=self.sleep,
            exit=self.exit,
            build_argv=argv,
        )

    def run(self, worker: Any) -> int | None:
        """Run the worker's life; return the exit code it asked for (None when it just returned)."""
        try:
            worker.run()
        except Exited as stop:
            return stop.code
        return self.exit_codes[0] if self.exit_codes else None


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


@pytest.fixture()
def harness(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, remote: dict[str, str]) -> Harness:
    """Every full-life test gets the local remote, so checkout works without GitHub."""
    return Harness(tmp_path, monkeypatch)


@pytest.fixture()
def dns_log(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every host name this process resolves (the worker's own network use, not subprocesses)."""
    import socket

    names: list[str] = []
    real = socket.getaddrinfo

    def recording(host: Any, *args: Any, **kwargs: Any) -> Any:
        names.append(str(host))
        return real(host, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", recording)
    return names


# A fake build command: reads the claim on stdin, prints a fixed outcome JSON on stdout.
OUTCOME_BUILD = """
import json, sys
claim = json.load(sys.stdin)
doc = {
    "schema": 1,
    "outcome": "ready-to-land",
    "admission_value": claim["admission_value"],
    "usage": {"cost_usd": 1.25, "input_tokens": 10},
    "run_record": {"steps": ["a", "b"]},
}
sys.stdout.write(json.dumps(doc, indent=3, sort_keys=False) + "\\n")
"""

SLEEP_BUILD = """
import os, sys, time
open(sys.argv[1], "w").write(str(os.getpid()))
time.sleep(120)
"""


def pid_gone(pid: int) -> bool:
    out = subprocess.run(
        ["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True, check=False
    ).stdout.strip()
    return out == "" or out.startswith("Z")


@pytest.fixture()
def outcome_build(harness: Harness) -> list[str]:
    return harness.script("outcome_build", OUTCOME_BUILD)


@pytest.fixture()
def claim_factory() -> Callable[..., dict[str, Any]]:
    return make_claim


@pytest.fixture()
def gone() -> Callable[[int], bool]:
    return pid_gone


@pytest.fixture()
def sleep_build(harness: Harness) -> list[str]:
    return harness.script("sleep_build", SLEEP_BUILD)
