"""Unit tests of the build runner: fake build commands are small Python scripts."""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from castline_worker import foundry
from castline_worker.models import Claim

BASE = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
SECRET = "admission-secret-value"


class FakeClock:
    def __init__(self) -> None:
        self._now = BASE
        self._lock = threading.Lock()

    def now(self) -> datetime:
        with self._lock:
            return self._now

    def advance(self, seconds: float) -> None:
        with self._lock:
            self._now += timedelta(seconds=seconds)


def make_claim(lease_minutes: float) -> tuple[bytes, Claim]:
    doc: dict[str, Any] = {
        "schema": 1,
        "claim_id": "c1",
        "item": "o/r#1",
        "repo": "o/r",
        "branch": "unit/1",
        "admission_value": SECRET,
        "lease_expires_at": (BASE + timedelta(minutes=lease_minutes)).isoformat(),
    }
    return json.dumps(doc).encode(), Claim.model_validate(doc)


def script(tmp_path: Path, body: str) -> list[str]:
    path = tmp_path / "fake_build.py"
    path.write_text(body)
    return [sys.executable, str(path)]


def run(
    tmp_path: Path, argv: list[str], clock: FakeClock | None = None, lease: float = 60, **kw: Any
) -> foundry.BuildResult:
    raw, claim = make_claim(lease)
    return foundry.run_build(
        raw,
        claim,
        {"PATH": os.environ["PATH"]},
        tmp_path,
        clock or FakeClock(),
        argv=argv,
        poll_interval=0.05,
        grace=kw.pop("grace", 2.0),
        **kw,
    )


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def test_build_argv_is_a_non_empty_tuple_of_strings() -> None:
    assert isinstance(foundry.BUILD_ARGV, tuple)
    assert foundry.BUILD_ARGV
    assert all(isinstance(p, str) and p for p in foundry.BUILD_ARGV)


def test_claim_goes_in_on_stdin_and_outcome_comes_back_byte_for_byte(tmp_path: Path) -> None:
    argv = script(
        tmp_path,
        "import sys\n"
        "claim = sys.stdin.read()\n"
        'sys.stdout.write(\'{"schema": 1,  "echo": %d}\' % len(claim))\n',
    )
    raw, _ = make_claim(60)
    result = run(tmp_path, argv)
    assert isinstance(result, foundry.Finished)
    assert result.outcome_raw == b'{"schema": 1,  "echo": %d}' % len(raw)


def test_a_valid_outcome_counts_when_the_exit_status_is_not_zero(tmp_path: Path) -> None:
    argv = script(tmp_path, "import sys\nprint('{\"schema\": 1}')\nsys.exit(3)\n")
    assert isinstance(run(tmp_path, argv), foundry.Finished)


@pytest.mark.parametrize("printed", ["", "not json", "[1, 2]", '{"a": 1} {"b": 2}'])
def test_stdout_that_is_not_one_json_object_is_no_outcome(tmp_path: Path, printed: str) -> None:
    argv = script(tmp_path, f"import sys\nsys.stdout.write({printed!r})\nsys.exit(2)\n")
    result = run(tmp_path, argv)
    assert isinstance(result, foundry.NoOutcome)
    assert result.returncode == 2


def test_stderr_tail_is_redacted_and_never_logs_the_admission_value(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = script(
        tmp_path,
        f"import sys\nsys.stderr.write('boom {SECRET} ' + 'x' * 900 + '\\n')\nsys.exit(1)\n",
    )
    result = run(tmp_path, argv)
    assert isinstance(result, foundry.NoOutcome)
    assert SECRET not in result.stderr_tail
    assert "[redacted]" in result.stderr_tail
    assert len(result.stderr_tail) <= foundry.TAIL_MAX
    captured = capsys.readouterr()
    assert SECRET not in captured.out + captured.err


def test_the_build_gets_exactly_the_given_environment(tmp_path: Path) -> None:
    argv = script(
        tmp_path,
        "import json, os, sys\nprint(json.dumps({'schema': 1, 'env': sorted(os.environ)}))\n",
    )
    raw, claim = make_claim(60)
    result = foundry.run_build(
        raw, claim, {"ONLY": "1"}, tmp_path, FakeClock(), argv=argv, poll_interval=0.05
    )
    assert isinstance(result, foundry.Finished)
    names = json.loads(result.outcome_raw)["env"]
    assert "ONLY" in names
    assert "CASTLINE_WORKER_AUTH" not in names


def test_the_guard_ends_a_sleeping_build_before_the_lease_ends(tmp_path: Path) -> None:
    pidfile = tmp_path / "pid"
    argv = script(
        tmp_path,
        "import os, sys, time\n"
        f"open({str(pidfile)!r}, 'w').write(str(os.getpid()))\n"
        "time.sleep(120)\n",
    )
    clock = FakeClock()  # the lease ends 6 minutes after hand-off: the guard acts at minute 1
    raw, claim = make_claim(6)
    outcome: list[foundry.BuildResult] = []

    def build() -> None:
        outcome.append(
            foundry.run_build(
                raw,
                claim,
                {"PATH": os.environ["PATH"]},
                tmp_path,
                clock,
                argv=argv,
                poll_interval=0.05,
                grace=2.0,
            )
        )

    thread = threading.Thread(target=build)
    thread.start()
    deadline = time.monotonic() + 10
    while not pidfile.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    time.sleep(0.2)
    assert thread.is_alive()  # the guard has not fired: the clock stands still
    clock.advance(59)
    time.sleep(0.3)
    assert thread.is_alive()
    clock.advance(2)  # now past lease - 5 min
    thread.join(timeout=15)
    assert not thread.is_alive()
    assert isinstance(outcome[0], foundry.LeaseGuardFired)
    assert clock.now() < claim.lease_expires_at
    pid = int(pidfile.read_text())
    assert not alive(pid)


def test_the_guard_kills_a_build_that_ignores_sigterm_and_its_children(tmp_path: Path) -> None:
    childfile = tmp_path / "child"
    argv = script(
        tmp_path,
        "import os, signal, subprocess, sys, time\n"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        "child = subprocess.Popen([sys.executable, '-c', "
        "'import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(120)'])\n"
        f"open({str(childfile)!r}, 'w').write(str(child.pid))\n"
        "time.sleep(120)\n",
    )
    clock = FakeClock()
    clock.advance(3600)  # already past the guard time: fires at the first poll
    start = time.monotonic()
    result = run(tmp_path, argv, clock, lease=6, grace=0.5)
    assert isinstance(result, foundry.LeaseGuardFired)
    assert time.monotonic() - start < 30
    deadline = time.monotonic() + 5
    while not childfile.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    if childfile.exists():
        child = int(childfile.read_text())
        deadline = time.monotonic() + 5
        while alive(child) and time.monotonic() < deadline:
            time.sleep(0.05)
        # a reaped-by-init child is gone; a zombie of ours would still answer, so allow only that
        assert not alive(child) or _is_zombie(child)


def _is_zombie(pid: int) -> bool:
    try:
        import subprocess

        state = subprocess.run(  # noqa: S603
            ["/bin/ps", "-o", "stat=", "-p", str(pid)],
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip()
    except OSError:
        return False
    return state.startswith("Z")


def test_the_build_runs_in_its_own_process_group(tmp_path: Path) -> None:
    argv = script(
        tmp_path,
        "import json, os\n"
        "print(json.dumps({'schema': 1, 'pgid': os.getpgid(0), 'pid': os.getpid()}))\n",
    )
    result = run(tmp_path, argv)
    assert isinstance(result, foundry.Finished)
    doc = json.loads(result.outcome_raw)
    assert doc["pgid"] == doc["pid"] != os.getpgid(0)


def test_outcome_dir_passes_out_file_and_reads_it_ignoring_stdout(tmp_path: Path) -> None:
    argv = script(
        tmp_path,
        "import sys\n"
        "out = sys.argv[sys.argv.index('--out') + 1]\n"
        'open(out, \'w\').write(\'{"schema": 1, "from": "file"}\')\n'
        "print('outcome: ' + out)\n",
    )
    runtime = tmp_path / "runtime"
    result = run(tmp_path, argv, outcome_dir=runtime)
    assert isinstance(result, foundry.Finished)
    assert result.outcome_raw == b'{"schema": 1, "from": "file"}'
    assert list(runtime.iterdir()) == []


def _slot_build(tmp_path: Path, outcome: str | None) -> list[str]:
    body = (
        "import json, os, pathlib, sys\n"
        "a = sys.argv\n"
        "slot = pathlib.Path(a[a.index('--workdir') + 1])\n"
        "assert '--keep' in a\n"
        "slot.mkdir(parents=True)\n"
        "tok = os.environ['GH_TOKEN']\n"
        "(slot / 'headless.log').write_text('start\\nERROR: no settings tok-' + tok + '\\n')\n"
    )
    if outcome is not None:
        body += (
            "out = a[a.index('--out') + 1]\n"
            f"open(out, 'w').write(json.dumps({{'schema': 1, 'outcome': {outcome!r}}}))\n"
        )
    return script(tmp_path, body)


def _run_slot(
    tmp_path: Path, argv: list[str], clock: FakeClock | None = None
) -> foundry.BuildResult:
    raw, claim = make_claim(60)
    return foundry.run_build(
        raw,
        claim,
        {"PATH": os.environ["PATH"], "GH_TOKEN": "ghs_secret"},
        tmp_path,
        clock or FakeClock(),
        argv=argv,
        poll_interval=0.05,
        grace=2.0,
        outcome_dir=tmp_path / "runtime",
    )


@pytest.mark.parametrize("outcome", ["unfinished", "escalated", "usage-limit"])
def test_a_build_that_did_not_succeed_logs_the_headless_tail_redacted(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], outcome: str
) -> None:
    result = _run_slot(tmp_path, _slot_build(tmp_path, outcome))
    assert isinstance(result, foundry.Finished)
    text = capsys.readouterr().out
    assert "build_log_tail" in text and "ERROR: no settings" in text
    assert "ghs_secret" not in text
    assert list((tmp_path / "runtime").iterdir()) == []


def _session_build(tmp_path: Path, outcome: str) -> list[str]:
    argv = _slot_build(tmp_path, outcome)
    with Path(argv[1]).open("a") as f:
        f.write(
            "logs = pathlib.Path(os.environ['HOME'], '.cache/sdlc-foundry/headless/clone')\n"
            "logs.mkdir(parents=True)\n"
            "(logs / '1.log').write_text('older session\\n')\n"
            "os.utime(logs / '1.log', (1, 1))\n"
            "(logs / '2.log').write_text('I stopped because of ' + tok + '\\n')\n"
            "os.utime(logs / '2.log', (2, 2))\n"
            "(logs / 'summary.log').write_text('summary line\\n')\n"
            "(logs / '3.log').symlink_to(logs / 'summary.log')\n"
        )
    return argv


def _run_with_home(tmp_path: Path, argv: list[str]) -> None:
    raw, claim = make_claim(60)
    foundry.run_build(
        raw,
        claim,
        {"PATH": os.environ["PATH"], "GH_TOKEN": "ghs_secret", "HOME": str(tmp_path / "home")},
        tmp_path,
        FakeClock(),
        argv=argv,
        poll_interval=0.05,
        grace=2.0,
        outcome_dir=tmp_path / "runtime",
    )


def test_an_escalated_build_logs_what_the_model_said_last(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _run_with_home(tmp_path, _session_build(tmp_path, "escalated"))
    text = capsys.readouterr().out
    assert "session_log_tail" in text and "I stopped because of [redacted]" in text
    assert "ghs_secret" not in text
    assert "older session" not in text and "summary line" not in text


def test_the_builds_clone_is_trusted_before_the_build_starts(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    (home / ".claude.json").write_text('{"projects": {"/other": {"hasTrustDialogAccepted": true}}}')
    argv = _slot_build(tmp_path, "done")
    seen = tmp_path / "seen.json"
    with Path(argv[1]).open("a") as f:
        f.write(
            "clone = pathlib.Path(sys.argv[sys.argv.index('--workdir') + 1], 'clone')\n"
            "doc = json.loads(pathlib.Path(os.environ['HOME'], '.claude.json').read_text())\n"
            f"pathlib.Path({str(seen)!r}).write_text(json.dumps([str(clone), doc]))\n"
        )
    _run_with_home(tmp_path, argv)
    clone, doc = json.loads(seen.read_text())
    assert doc["projects"][clone] == {"hasTrustDialogAccepted": True}
    assert "/other" in doc["projects"]


def test_a_successful_build_logs_no_session_tail(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _run_with_home(tmp_path, _session_build(tmp_path, "done"))
    assert "session_log_tail" not in capsys.readouterr().out


def test_build_without_outcome_logs_the_tail(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    result = _run_slot(tmp_path, _slot_build(tmp_path, None))
    assert isinstance(result, foundry.NoOutcome)
    assert "build_log_tail" in capsys.readouterr().out


def test_a_build_ended_by_the_lease_guard_logs_the_tail(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = _slot_build(tmp_path, None)
    started = tmp_path / "started"
    with Path(argv[1]).open("a") as f:
        f.write(f"import time\npathlib.Path({str(started)!r}).touch()\ntime.sleep(60)\n")
    clock = FakeClock()

    def expire() -> None:
        until = time.monotonic() + 20
        while not started.exists() and time.monotonic() < until:
            time.sleep(0.02)
        clock.advance(3600)

    thread = threading.Thread(target=expire, daemon=True)
    thread.start()
    result = _run_slot(tmp_path, argv, clock)
    thread.join(timeout=5)
    assert isinstance(result, foundry.LeaseGuardFired)
    text = capsys.readouterr().out
    assert "build_log_tail" in text and "ghs_secret" not in text


@pytest.mark.parametrize("outcome", ["done", "ready-to-land"])
def test_a_successful_build_logs_no_tail(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], outcome: str
) -> None:
    result = _run_slot(tmp_path, _slot_build(tmp_path, outcome))
    assert isinstance(result, foundry.Finished)
    assert "build_log_tail" not in capsys.readouterr().out


def test_outcome_dir_without_a_written_file_is_no_outcome(tmp_path: Path) -> None:
    argv = script(tmp_path, "print('{\"schema\": 1}')\n")
    result = run(tmp_path, argv, outcome_dir=tmp_path / "runtime")
    assert isinstance(result, foundry.NoOutcome)
