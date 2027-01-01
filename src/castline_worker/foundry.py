"""Run the pinned sdlc-foundry build command for one claim, under a lease guard.

The claim goes to the build command on stdin and its log lines come back on stderr. The outcome is
one JSON object: with `outcome_dir` the build writes it to a file under that directory (removed
afterwards) and stdout is ignored; without it the outcome is read from stdout.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import signal
import subprocess  # nosec B404 - fixed argv, no shell
import tempfile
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
# `cplat dispatch build-claim <claim file> --out <outcome file>` takes files: the claim is named
# through /dev/stdin, and run_build appends `--out <file>` with a file in its own directory under
# the runtime dir (the release renames a temp file into the --out directory, which /dev does not
# allow) and reads the outcome from it; the `outcome: <path>` line on stdout is ignored.
BUILD_ARGV: tuple[str, ...] = (
    "cplat",
    "dispatch",
    "build-claim",
    "/dev/stdin",
)

GRACE_SECONDS = 20.0
POLL_SECONDS = 1.0
LOG_LINE_MAX = 500
TAIL_LINES = 20
TAIL_MAX = 2000
# build-claim writes the headless session's output only to <workdir>/headless.log and deletes
# the workdir afterwards; with --workdir under our own directory and --keep it survives until
# we wipe it.
LOG_TAIL_LINES = 40
# Where the pinned release writes each session's log, under the build's HOME: <repo>/<time>.log.
SESSION_LOG_DIR = (".cache", "sdlc-foundry", "headless")
# Every other end of a build logs the tail: the log is gone afterwards, and an escalated unit
# or one the lease guard stopped is as hard to explain without it as an unfinished one.
SUCCESS_OUTCOMES = frozenset({"ready-to-land", "done"})
SECRET_ENV = ("GH_TOKEN", "GITHUB_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY")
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
    outcome_dir: Path | None = None,
) -> BuildResult:
    """Run `argv` with the claim on stdin; end it `margin` before the lease runs out.

    With `outcome_dir`, `--out <file>` is appended and the outcome is read from that file.
    """
    if outcome_dir is None:
        return _run(
            claim_raw, claim, env, cwd, clock, list(argv), margin, poll_interval, grace, None
        )
    outcome_dir.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="outcome-", dir=outcome_dir))
    out = work / "outcome.json"
    slot = work / "slot"
    try:
        _trust(env, slot / "clone")
        result = _run(
            claim_raw,
            claim,
            env,
            cwd,
            clock,
            [*argv, "--out", str(out), "--workdir", str(slot), "--keep"],
            margin,
            poll_interval,
            grace,
            out,
        )
        if not _succeeded(result):
            _log_tail("build_log_tail", slot / "headless.log", claim, env)
            session = _session_log(env)
            if session is not None:
                _log_tail("session_log_tail", session, claim, env)
        return result
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _trust(env: Mapping[str, str], clone: Path) -> None:
    """Mark the build's own clone as trusted in its ~/.claude.json. Claude wants the exact folder, a
    trusted parent does not count: without it Claude ignores the repo's allowlist, and its warning
    about that stands in front of the question an escalated unit asks the owner."""
    home = env.get("HOME")
    if not home:
        return
    path = Path(home) / ".claude.json"
    try:
        doc = json.loads(path.read_text())
    except (OSError, ValueError):
        doc = {}
    for folder in {str(clone), str(clone.resolve())}:
        doc.setdefault("projects", {})[folder] = {"hasTrustDialogAccepted": True}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc))


def _succeeded(result: BuildResult) -> bool:
    if not isinstance(result, Finished):
        return False
    try:
        doc: Any = json.loads(result.outcome_raw)
    except ValueError:
        return False
    return isinstance(doc, dict) and doc.get("outcome") in SUCCESS_OUTCOMES


def redact(text: str, secrets: Sequence[str]) -> str:
    for value in secrets:
        if value:
            text = text.replace(value, REDACTED)
    return text


def _session_log(env: Mapping[str, str]) -> Path | None:
    """The newest log of the model's own session: headless.log only has the wrapper's lines."""
    home = env.get("HOME")
    if not home:
        return None
    found: list[tuple[float, Path]] = []
    for path in Path(home, *SESSION_LOG_DIR).glob("*/*.log"):
        # summary.log is the wrapper's one line per run; a link could name any file of the pod
        if path.name == "summary.log" or path.is_symlink() or not path.is_file():
            continue
        with contextlib.suppress(OSError):
            found.append((path.stat().st_mtime, path))
    return max(found)[1] if found else None


def _log_tail(event: str, path: Path, claim: Claim, env: Mapping[str, str]) -> None:
    """Log the last lines of a build's log, with every credential value redacted."""
    try:
        lines = path.read_text(errors="replace").splitlines()[-LOG_TAIL_LINES:]
    except OSError:
        return
    secrets = [claim.admission_value.get_secret_value(), *(env.get(k, "") for k in SECRET_ENV)]
    log.warning(
        event,
        claim_id=claim.claim_id,
        lines=[redact(line, secrets)[:500] for line in lines],
    )


def _run(
    claim_raw: bytes,
    claim: Claim,
    env: Mapping[str, str],
    cwd: Path,
    clock: Clock,
    argv: list[str],
    margin: timedelta,
    poll_interval: float,
    grace: float,
    outcome_file: Path | None,
) -> BuildResult:
    secret = claim.admission_value.get_secret_value()
    deadline = claim.lease_expires_at - margin
    proc = subprocess.Popen(  # noqa: S603  # nosec B603 - argv is a fixed tuple, no shell
        argv,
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
    stdout = b"".join(out)
    if outcome_file is not None:
        try:
            stdout = outcome_file.read_bytes()
        except OSError:
            stdout = b""
    return _result(proc.returncode, stdout, tail)


def _result(returncode: int | None, stdout: bytes, tail: deque[str]) -> BuildResult:
    stderr_tail = "\n".join(tail)[-TAIL_MAX:]
    try:
        doc: Any = json.loads(stdout)
    except ValueError:
        return NoOutcome(returncode, stderr_tail)
    if not isinstance(doc, dict):
        return NoOutcome(returncode, stderr_tail)
    return Finished(stdout)
