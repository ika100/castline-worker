"""Unit tests of the worker's own seams: default exit, readiness flag, SIGTERM path."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import pytest

from castline_worker import worker as worker_module
from castline_worker.config import Settings
from castline_worker.control import NoClaim
from castline_worker.worker import Lifecycle, Worker
from castline_worker.workspace import Workspace


class IdleControl:
    """Answers every claim with 204 and records the calls."""

    def __init__(self) -> None:
        self.claims = 0
        self.checks = 0
        self.answered = threading.Event()

    def claim(self) -> NoClaim:
        self.claims += 1
        self.answered.set()
        return NoClaim(reason="none ready")

    def post_checks(self, report: object) -> None:
        self.checks += 1


@pytest.fixture()
def settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    for name, value in {
        "CASTLINE_CONTROL_URL": "http://castline-control",
        "CASTLINE_WORKER_AUTH": "auth-value",
        "HOSTNAME": "worker-0",
        "HTTPS_PROXY": "http://127.0.0.1:9",
        "CASTLINE_CLAUDE_AUTH": "subscription",
        "CASTLINE_SDLC_FOUNDRY_VERSION_FILE": str(tmp_path / "version"),
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(worker_module.isolation, "violations", lambda *a, **k: [])
    return Settings()  # type: ignore[call-arg]


def test_lifecycle_exit_flushes_then_leaves_the_process(monkeypatch: pytest.MonkeyPatch) -> None:
    codes: list[int] = []
    monkeypatch.setattr(worker_module.os, "_exit", codes.append)
    Lifecycle.exit(7)
    assert codes == [7]


def test_terminate_ends_the_claim_loop_wipes_and_does_not_exit(
    settings: Settings, tmp_path: Path
) -> None:
    worktree, runtime = tmp_path / "wt", tmp_path / "rt"
    workspace = Workspace(worktree, runtime)
    control = IdleControl()
    exits: list[int] = []
    worker = Worker(
        settings=settings,
        control=control,  # type: ignore[arg-type]
        workspace=workspace,
        exit=exits.append,
    )
    thread = threading.Thread(target=worker.run, daemon=True)
    thread.start()
    assert control.answered.wait(10)
    assert worker.ready.is_set()  # a 204 counts as the first answer
    (worktree / "left-over").write_text("x")
    worker.terminate()
    thread.join(timeout=10)
    assert not thread.is_alive()
    assert exits == []  # SIGTERM: the lifespan ends the process, not the worker
    assert list(worktree.iterdir()) == []
    assert control.claims == 1  # never asked twice while idle-waiting


def test_invalid_auth_mode_holds_without_claiming_and_ends_on_terminate(
    settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CASTLINE_CLAUDE_AUTH", "Subscription")
    held = Settings()  # type: ignore[call-arg]
    assert held.claude_auth_mode is None
    control = IdleControl()
    exits: list[int] = []
    worker = Worker(
        settings=held,
        control=control,  # type: ignore[arg-type]
        workspace=Workspace(tmp_path / "wt", tmp_path / "rt"),
        exit=exits.append,
    )
    thread = threading.Thread(target=worker.run, daemon=True)
    thread.start()
    assert not control.answered.wait(0.5)
    worker.terminate()
    thread.join(timeout=10)
    assert not thread.is_alive()
    assert control.claims == 0
    assert not worker.ready.is_set()
    assert exits == []


def test_violation_exits_one_before_any_control_call(
    settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(worker_module.isolation, "violations", lambda *a, **k: ["a violation"])
    control: Any = IdleControl()
    exits: list[int] = []
    worker = Worker(
        settings=settings,
        control=control,
        workspace=Workspace(tmp_path / "wt", tmp_path / "rt"),
        exit=exits.append,
    )
    worker.run()
    assert exits == [1]
    assert control.claims == 0
    assert not worker.ready.is_set()


def test_a_checks_report_control_did_not_take_is_sent_again_soon(
    settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(worker_module, "run_checks", lambda _settings: object())
    calls: list[str] = []
    naps: list[float] = []

    class FlakyControl(IdleControl):
        def post_checks(self, report: object) -> None:
            calls.append("post")
            if len(calls) == 1:
                raise worker_module.ControlUnavailable("checks: ConnectError")

    def nap(seconds: float) -> None:
        naps.append(seconds)
        if len(naps) >= 2:
            worker.terminate()

    worker = Worker(
        settings=settings,
        control=FlakyControl(),  # type: ignore[arg-type]
        workspace=Workspace(tmp_path / "wt", tmp_path / "rt"),
        exit=lambda _code: None,
        sleep=nap,
    )
    worker._checks_loop()
    assert calls == ["post", "post"]
    assert naps == [worker_module.CHECKS_RETRY_SECONDS, worker_module.CHECKS_SECONDS]
    assert worker_module.CHECKS_RETRY_SECONDS <= 15
