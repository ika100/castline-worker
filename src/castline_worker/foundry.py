"""Run the pinned sdlc-foundry build command for one claim, under a lease guard.

The claim goes to the build command on stdin, its outcome comes back as one JSON object on stdout
and its log lines on stderr. Nothing is written to disk here.
"""

from __future__ import annotations

import contextlib
import json
import os
import signal
import subprocess  # nosec B404 - fixed argv, no shell
import threading
from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import IO, Any

import structlog

from castline_worker.clock import Clock
from castline_worker.models import Claim

# The remote-slot build command of the pinned release (sdlc-foundry spec 265). The release's
# `cplat dispatch build-claim <claim file> --out <outcome file>` takes files, so stdin and
# stdout are named through the device files. HUMAN STEP: confirm against the pinned release
# that stdout carries only the outcome document (the release also prints an `outcome: <path>`
# line).
BUILD_ARGV: tuple[str, ...] = (
    "cplat",
    "dispatch",
    "build-claim",
    "/dev/stdin",
    "--out",
    "/dev/stdout",
)

GRACE_SECONDS = 20.0
POLL_SECONDS = 1.0
LOG_LINE_MAX = 500
TAIL_LINES = 20
TAIL_MAX = 2000
REDACTED = "[redacted]"

log = structlog.get_logger()


@dataclass(frozen=True)
class Finished:
    outcome_raw: bytes


@dataclass(frozen=True)
class LeaseGuardFired:
    pass


@dataclass(frozen=True)
class NoOutcome:
    returncode: int | None
    stderr_tail: str


BuildResult = Finished | LeaseGuardFired | NoOutcome


def _redact(line: str, secret: str) -> str:
    if secret:
        line = line.replace(secret, REDACTED)
    return line[:LOG_LINE_MAX]


def _write_stdin(pipe: IO[bytes], data: bytes) -> None:
    with contextlib.suppress(OSError), pipe:
        pipe.write(data)


def _read_all(pipe: IO[bytes], sink: list[bytes]) -> None:
    with contextlib.suppress(OSError, ValueError):
        sink.append(pipe.read())


def _stream_stderr(pipe: IO[bytes], secret: str, tail: deque[str], claim_id: str) -> None:
    with contextlib.suppress(OSError, ValueError):
        for raw in pipe:
            line = _redact(raw.decode("utf-8", "replace").rstrip("\r\n"), secret)
            tail.append(line)
            log.info("build_stderr", claim_id=claim_id, line=line)


def _signal_group(pid: int, sig: int) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(pid, sig)


def _end_group(proc: subprocess.Popen[bytes], grace: float) -> None:
    _signal_group(proc.pid, signal.SIGTERM)
    try:
        proc.wait(timeout=grace)
    except subprocess.TimeoutExpired:
        pass
    # The leader may be gone while children live on: the group gets SIGKILL either way.
    _signal_group(proc.pid, signal.SIGKILL)
    proc.wait()


def run_build(
    claim_raw: bytes,
    claim: Claim,
    env: Mapping[str, str],
    cwd: Path,
    clock: Clock,
    argv: Sequence[str] = BUILD_ARGV,
    margin: timedelta = timedelta(minutes=5),
    *,
    poll_interval: float = POLL_SECONDS,
    grace: float = GRACE_SECONDS,
) -> BuildResult:
    """Run `argv` with the claim on stdin; end it `margin` before the lease runs out."""
    secret = claim.admission_value.get_secret_value()
    deadline = claim.lease_expires_at - margin
    proc = subprocess.Popen(  # noqa: S603  # nosec B603 - argv is a fixed tuple, no shell
        list(argv),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=cwd,
        env=dict(env),
        start_new_session=True,
    )
    if proc.stdin is None or proc.stdout is None or proc.stderr is None:
        raise RuntimeError("build process started without its pipes")
    out: list[bytes] = []
    tail: deque[str] = deque(maxlen=TAIL_LINES)
    workers: list[threading.Thread] = [
        threading.Thread(target=_write_stdin, args=(proc.stdin, claim_raw), daemon=True),
        threading.Thread(target=_read_all, args=(proc.stdout, out), daemon=True),
        threading.Thread(
            target=_stream_stderr, args=(proc.stderr, secret, tail, claim.claim_id), daemon=True
        ),
    ]
    for worker in workers:
        worker.start()

    fired = False
    try:
        while True:
            try:
                proc.wait(timeout=poll_interval)
                break
            except subprocess.TimeoutExpired:
                pass
            if clock.now() >= deadline:
                fired = True
                log.warning("lease_guard_fired", claim_id=claim.claim_id)
                _end_group(proc, grace)
                break
    except BaseException:
        _signal_group(proc.pid, signal.SIGKILL)
        proc.wait()
        raise
    finally:
        # Stragglers of the group must not hold the pipes open.
        _signal_group(proc.pid, signal.SIGKILL)
        for worker in workers:
            worker.join(timeout=5)

    if fired:
        return LeaseGuardFired()
    return _result(proc.returncode, b"".join(out), tail)


def _result(returncode: int | None, stdout: bytes, tail: deque[str]) -> BuildResult:
    stderr_tail = "\n".join(tail)[-TAIL_MAX:]
    try:
        doc: Any = json.loads(stdout)
    except ValueError:
        return NoOutcome(returncode, stderr_tail)
    if not isinstance(doc, dict):
        return NoOutcome(returncode, stderr_tail)
    return Finished(stdout)
