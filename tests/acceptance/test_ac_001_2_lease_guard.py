"""AC-001.2: a build still running 5 minutes before the lease ends is ended; no outcome; exit."""

from __future__ import annotations

import json
import os
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any


def test_ac_001_2_guard_ends_build_before_lease_six_minute_lease(  # AC-001.2
    harness: Any, sleep_build: list[str], claim_factory: Any, gone: Any
) -> None:
    harness.use_speed_clock(100.0)  # one real second is 100 s of clock time
    pidfile = harness.tmp / "build.pid"
    handoff = harness.clock.now()
    claim = claim_factory(handoff, lease_minutes=6)
    lease = datetime.fromisoformat(claim["lease_expires_at"])
    assert lease - handoff == timedelta(minutes=6)
    fake = harness.control(claim)

    started = time.monotonic()
    code = harness.run(harness.worker(fake, sleep_build + [str(pidfile)]))
    elapsed = time.monotonic() - started

    ended_at = harness.clock.now()
    assert code == 1  # the worker is gone, and not as a success
    assert pidfile.exists(), "the build command was started"
    assert gone(int(pidfile.read_text())), "the build command was ended"
    assert ended_at < lease, "the worker was gone before the lease ended"
    assert elapsed < 60  # the fake build sleeps 120 s: it was ended, not waited for
    assert fake.outcomes == []  # no outcome: the lease runs out with no slot building


def test_ac_001_2_run_build_reports_lease_guard_fired(  # AC-001.2
    harness: Any, sleep_build: list[str], claim_factory: Any, gone: Any
) -> None:
    from castline_worker.models import Claim

    from castline_worker import foundry

    harness.use_speed_clock(100.0)
    pidfile = harness.tmp / "build2.pid"
    doc = claim_factory(harness.clock.now(), lease_minutes=6)
    raw = json.dumps(doc).encode()
    claim = Claim.model_validate(doc)

    result = foundry.run_build(
        raw,
        claim,
        {"PATH": os.environ["PATH"]},
        Path(harness.tmp),
        harness.clock,
        argv=sleep_build + [str(pidfile)],
    )

    assert isinstance(result, foundry.LeaseGuardFired)
    assert gone(int(pidfile.read_text()))
    assert harness.clock.now() < datetime.fromisoformat(doc["lease_expires_at"])


def test_ac_001_2_run_build_finishing_before_guard_returns_outcome(  # AC-001.2
    harness: Any, outcome_build: list[str], claim_factory: Any
) -> None:
    from castline_worker.models import Claim

    from castline_worker import foundry

    doc = claim_factory(harness.clock.now())
    result = foundry.run_build(
        json.dumps(doc).encode(),
        Claim.model_validate(doc),
        {"PATH": os.environ["PATH"]},
        Path(harness.tmp),
        harness.clock,
        argv=outcome_build,
    )
    assert isinstance(result, foundry.Finished)
    assert json.loads(result.outcome_raw)["outcome"] == "ready-to-land"


def test_ac_001_2_claim_with_less_than_five_minutes_left_is_not_built(  # AC-001.2
    harness: Any, sleep_build: list[str], claim_factory: Any
) -> None:
    pidfile = harness.tmp / "never.pid"
    fake = harness.control(claim_factory(harness.clock.now(), lease_minutes=4))
    code = harness.run(harness.worker(fake, sleep_build + [str(pidfile)]))
    assert code == 1
    assert not pidfile.exists()
    assert fake.outcomes == []
