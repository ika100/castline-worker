"""One container life of the worker: guard, wipe, claim, build, report, wipe, exit.

A single background thread runs `Worker.run()`; the checks loop and the token refresher are two
small helper threads that live only as long as they are needed. Every end of the life yields an
exit code, the disk is wiped, and only then `exit` is called (the tests' `exit` raises).
"""

from __future__ import annotations

import contextlib
import os
import sys
import threading
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta

import structlog

from castline_worker import fake_model, isolation, nix_seed
from castline_worker.checks import run_checks
from castline_worker.clock import Clock, SystemClock
from castline_worker.config import Settings
from castline_worker.control import (
    Claimed,
    ControlClient,
    ControlError,
    ControlUnavailable,
    NoClaim,
    WorkerAuthRefused,
    WorkerBug,
)
from castline_worker.foundry import BUILD_ARGV, Finished, LeaseGuardFired, NoOutcome, run_build
from castline_worker.models import Claim, ItemToken, check_outcome_rules
from castline_worker.workspace import CheckoutError, Workspace

log = structlog.get_logger()

CLAIM_IDLE_SECONDS = 15.0
CLAIM_BACKOFF_SECONDS = (15.0, 30.0, 60.0)
RETRY_SECONDS = 30.0
CHECKS_SECONDS = 600.0
# a report control did not take (control not up yet when the pod starts) is sent again soon,
# so `castline check` right after the install sees every worker
CHECKS_RETRY_SECONDS = 10.0
LEASE_MARGIN = timedelta(minutes=5)
TOKEN_REFRESH_BEFORE = timedelta(minutes=10)
REFRESH_POLL_SECONDS = 1.0
JOIN_SECONDS = 15.0


class Lifecycle:
    """The real end of the process: flush the logs, then leave without running atexit hooks."""

    @staticmethod
    def exit(code: int) -> None:
        for stream in (sys.stdout, sys.stderr):
            with contextlib.suppress(Exception):
                stream.flush()
        os._exit(code)


class _End(Exception):  # noqa: N818 - control flow, not an error
    """The life is over with this exit code."""

    def __init__(self, code: int) -> None:
        super().__init__(code)
        self.code = code


class _AbortClock:
    """Clock for the lease guard: once the build must end, it reads as far in the future."""

    def __init__(self, clock: Clock, abort: threading.Event) -> None:
        self._clock = clock
        self._abort = abort

    def now(self) -> datetime:
        if self._abort.is_set():
            return datetime.max.replace(tzinfo=UTC)
        return self._clock.now()


class Worker:
    def __init__(
        self,
        settings: Settings,
        control: ControlClient,
        workspace: Workspace,
        clock: Clock | None = None,
        sleep: Callable[[float], None] | None = None,
        exit: Callable[[int], None] = Lifecycle.exit,  # noqa: A002 - name fixed by the design
        build_argv: Sequence[str] | None = None,
    ) -> None:
        self.settings = settings
        self.control = control
        self.workspace = workspace
        self.clock: Clock = clock or SystemClock()
        self._sleep = sleep
        self._exit = exit
        self._argv = build_argv
        self.ready = threading.Event()  # a claim call was answered 200 or 204
        self._abort = threading.Event()  # the running build must end
        self._done = threading.Event()  # the life is over: helper threads stop
        self._refresh_stop = threading.Event()
        self._terminated = False
        self._token: ItemToken | None = None

    # -- control from outside ------------------------------------------------------------------
    def terminate(self) -> None:
        """SIGTERM: end a running build and stop; the caller wipes, `exit` is not called."""
        self._terminated = True
        self._abort.set()
        self._done.set()
        self._refresh_stop.set()

    def _nap(self, seconds: float, stop: threading.Event | None = None) -> None:
        if self._sleep is not None:
            self._sleep(seconds)
        else:
            (stop or self._done).wait(seconds)

    # -- the life ------------------------------------------------------------------------------
    def run(self) -> None:
        found = isolation.violations(os.environ, os.getuid())
        if found:
            for line in found:
                log.error("isolation_violation", violation=line)
            self._exit(1)
            return
        fake_model.announce(self.settings)
        code = 1
        try:
            try:
                self.workspace.wipe()
                nix_seed.seed()
                threading.Thread(target=self._checks_loop, daemon=True).start()
                code = self._life()
            except _End as end:
                code = end.code
            except Exception as exc:  # a worker bug: log, end the life
                log.error("worker_failed", error=type(exc).__name__)
                code = 1
        finally:
            self._done.set()
            self._abort.set()
            self._wipe()
        if self._terminated:
            return
        self._exit(code)

    def _wipe(self) -> None:
        try:
            self.workspace.wipe()
        except OSError as exc:
            log.error("wipe_failed", error=type(exc).__name__)

    def _hold(self) -> None:
        """No valid Claude auth mode: claim nothing, stay not ready until terminated."""
        missing = not (self.settings.claude_auth or "").strip()
        reason = "missing" if missing else "not subscription or api-key"
        log.error("claude_auth_mode_invalid", reason=reason)
        while True:
            if self._abort.is_set():
                raise _End(1)
            self._nap(CLAIM_IDLE_SECONDS)

    def _life(self) -> int:
        if self.settings.claude_auth_mode is None:
            self._hold()
        claimed = self._claim()
        claim = claimed.claim
        log.info("claim_received", claim_id=claim.claim_id, item_id=claim.item_id)
        self._validate(claim)
        first = self._first_token(claim)
        self._token = first
        refresher = threading.Thread(target=self._refresh_loop, args=(claim,), daemon=True)
        refresher.start()
        try:
            try:
                cwd = self.workspace.checkout(claim)
            except CheckoutError as exc:
                log.error("checkout_failed", claim_id=claim.claim_id, reason=str(exc)[:200])
                raise _End(1) from exc
            result = run_build(
                claimed.raw,
                claim,
                fake_model.build_env(
                    self.settings,
                    claim,
                    self.workspace.build_env(self.settings, first.token),
                ),
                cwd,
                _AbortClock(self.clock, self._abort),
                argv=BUILD_ARGV if self._argv is None else self._argv,
                outcome_dir=self.workspace.runtime if self._argv is None else None,
            )
        finally:
            self._refresh_stop.set()
            refresher.join(timeout=JOIN_SECONDS)
        if self._abort.is_set():
            log.error("build_ended_early", claim_id=claim.claim_id)
            return 1
        if isinstance(result, LeaseGuardFired):
            return 1
        if isinstance(result, NoOutcome):
            log.error(
                "build_without_outcome", claim_id=claim.claim_id, returncode=result.returncode
            )
            return 1
        assert isinstance(result, Finished)  # nosec B101 - type narrowing only
        problems = check_outcome_rules(result.outcome_raw, claim)
        if problems:
            log.error("outcome_rules_violated", claim_id=claim.claim_id, problems=problems)
            return 1
        return self._report(claim, result.outcome_raw)

    # -- claim ---------------------------------------------------------------------------------
    def _claim(self) -> Claimed:
        failures = 0
        while True:
            if self._abort.is_set():
                raise _End(1)
            try:
                answer = self.control.claim()
            except ControlUnavailable:
                delay = CLAIM_BACKOFF_SECONDS[min(failures, len(CLAIM_BACKOFF_SECONDS) - 1)]
                failures += 1
                log.warning("control_unavailable", retry_in=delay)
                self._nap(delay)
                continue
            except (WorkerAuthRefused, WorkerBug) as exc:
                log.error("claim_refused", error=type(exc).__name__)
                raise _End(1) from exc
            failures = 0
            self.ready.set()
            if isinstance(answer, NoClaim):
                log.info("no_claim", reason=answer.reason)
                self._nap(CLAIM_IDLE_SECONDS)
                continue
            return answer

    def _validate(self, claim: Claim) -> None:
        reason = None
        if claim.resume and not claim.resume_commit:
            reason = "resume claim without resume_commit"
        elif not claim.issue_ok():
            reason = "issue text does not match its sha256"
        elif claim.lease_expires_at - self.clock.now() <= LEASE_MARGIN:
            reason = "lease ends within 5 minutes"
        if reason:
            log.error("claim_not_built", claim_id=claim.claim_id, reason=reason)
            raise _End(1)

    # -- item token ----------------------------------------------------------------------------
    def _first_token(self, claim: Claim) -> ItemToken:
        while True:
            try:
                token = self.control.mint_token(claim)
                self.workspace.write_token(token)
                return token
            except ControlUnavailable:
                if self.clock.now() >= claim.lease_expires_at - LEASE_MARGIN:
                    log.error("token_unavailable_until_lease_guard", claim_id=claim.claim_id)
                    raise _End(1) from None
                self._nap(RETRY_SECONDS)
            except ControlError as exc:
                log.error("token_refused", claim_id=claim.claim_id, error=type(exc).__name__)
                raise _End(1) from exc

    def _refresh_loop(self, claim: Claim) -> None:
        stop = self._refresh_stop
        while not stop.is_set():
            token = self._token
            if token is not None and token.expires_at - self.clock.now() >= TOKEN_REFRESH_BEFORE:
                stop.wait(REFRESH_POLL_SECONDS)
                continue
            try:
                fresh = self.control.mint_token(claim)
                self.workspace.write_token(fresh)
                self._token = fresh
            except ControlUnavailable:
                self._nap(RETRY_SECONDS, stop)
                continue
            except (ControlError, OSError) as exc:
                log.error("token_refresh_failed", claim_id=claim.claim_id, error=type(exc).__name__)
                self._abort.set()  # the lease guard ends the build
                return
            stop.wait(REFRESH_POLL_SECONDS)

    # -- report --------------------------------------------------------------------------------
    def _report(self, claim: Claim, raw: bytes) -> int:
        while True:
            try:
                result = self.control.report_outcome(claim, raw)
            except ControlUnavailable:
                if self.clock.now() >= claim.lease_expires_at:
                    log.error("outcome_not_accepted_before_lease_end", claim_id=claim.claim_id)
                    return 1
                self._nap(RETRY_SECONDS)
                continue
            except ControlError as exc:
                log.error("outcome_refused", claim_id=claim.claim_id, error=type(exc).__name__)
                return 1
            log.info("outcome_reported", claim_id=claim.claim_id, result=result)
            return 0

    # -- checks --------------------------------------------------------------------------------
    def _checks_loop(self) -> None:
        while not self._done.is_set():
            delay = CHECKS_SECONDS
            try:
                self.control.post_checks(run_checks(self.settings))
            except Exception as exc:  # retried soon
                log.warning("checks_report_failed", error=type(exc).__name__)
                delay = CHECKS_RETRY_SECONDS
            self._nap(delay)
