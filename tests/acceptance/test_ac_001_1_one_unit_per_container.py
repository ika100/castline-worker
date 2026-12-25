"""AC-001.1: ready after the first claim answer; one unit per container life; pinned build."""

from __future__ import annotations

import http.server
import json
import re
import threading
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]

STDIN_BUILD = """
import json, sys
raw = sys.stdin.read()
open(sys.argv[1], "a").write("started\\n")
open(sys.argv[2], "w").write(raw)
claim = json.loads(raw)
print(json.dumps({"schema": 1, "outcome": "done", "admission_value": claim["admission_value"]}))
"""


def test_ac_001_1_worker_builds_one_unit_and_exits_after_outcome(harness: Any) -> None:  # AC-001.1
    marker, stdin_copy = harness.tmp / "started", harness.tmp / "stdin"
    argv = harness.script("stdin_build", STDIN_BUILD) + [str(marker), str(stdin_copy)]
    fake = harness.control()
    code = harness.run(harness.worker(fake, argv))

    assert code == 0
    assert marker.read_text().splitlines() == ["started"]  # one build
    assert len(fake.claims) == 1  # one claim per container life
    assert len(fake.outcomes) == 1
    # the claim goes to the build command unchanged, on stdin
    assert stdin_copy.read_bytes() == fake.claim_raw
    # exit only after the outcome was reported
    order = [r.url.path for r in fake.requests if not r.url.path.endswith("/checks")]
    assert order[0] == "/v1/slots/claim"
    assert order[-1] == "/v1/claims/claim-1/outcome"


def test_ac_001_1_claim_call_shape(harness: Any) -> None:  # AC-001.1
    fake = harness.control()
    client = harness.client(fake)
    from castline_worker.control import Claimed

    answer = client.claim()
    assert isinstance(answer, Claimed)
    assert answer.raw == fake.claim_raw
    request = fake.claims[0]
    assert request.method == "POST"
    assert request.headers["authorization"] == "Bearer worker-auth-secret-value"
    assert json.loads(request.content) == {"worker_id": "worker-pod-0"}
    # the admission value is not known before the claim: the claim call carries none
    assert "x-castline-admission-value" not in request.headers
    assert request.extensions["timeout"]["connect"] == 5


def test_ac_001_1_claim_204_gives_reason_no_claim(harness: Any) -> None:  # AC-001.1
    from castline_worker.control import Claimed

    fake = harness.control()
    fake.claim_default = "204"
    fake.claim_reason = "slots full"
    answer = harness.client(fake).claim()
    assert not isinstance(answer, Claimed)
    assert answer.reason == "slots full"


def test_ac_001_1_claim_401_is_worker_auth_refused(harness: Any) -> None:  # AC-001.1
    from castline_worker import control

    fake = harness.control()
    fake.claim_answers = [
        httpx.Response(401, json={"detail": {"code": "worker_auth", "message": "bad"}})
    ]
    with pytest.raises(control.WorkerAuthRefused):
        harness.client(fake).claim()


@pytest.mark.parametrize("answer", [httpx.Response(503), httpx.Response(418)])
def test_ac_001_1_claim_unavailable(  # AC-001.1
    harness: Any, answer: httpx.Response
) -> None:
    from castline_worker import control

    fake = harness.control()
    fake.claim_answers = [answer]
    with pytest.raises(control.ControlUnavailable):
        harness.client(fake).claim()


def test_ac_001_1_claim_422_is_worker_bug(harness: Any) -> None:  # AC-001.1
    from castline_worker import control

    fake = harness.control()
    fake.claim_answers = [httpx.Response(422, json={"detail": []})]
    with pytest.raises(control.WorkerBug):
        harness.client(fake).claim()


def test_ac_001_1_worker_auth_failure_exits_one(  # AC-001.1
    harness: Any, outcome_build: list[str]
) -> None:
    fake = harness.control()
    fake.claim_answers = [
        httpx.Response(401, json={"detail": {"code": "worker_auth", "message": "bad"}})
    ]
    assert harness.run(harness.worker(fake, outcome_build)) == 1
    assert not fake.outcomes


def test_ac_001_1_claim_backoff_when_control_unavailable(  # AC-001.1
    harness: Any, outcome_build: list[str]
) -> None:
    fake = harness.control()
    fake.claim_answers = [httpx.Response(503) for _ in range(4)]
    assert harness.run(harness.worker(fake, outcome_build)) == 0
    claim_sleeps = [s for s in harness.sleeps if s in (15, 30, 60)]
    assert claim_sleeps[:4] == [15, 30, 60, 60]
    assert len(fake.claims) == 5


def test_ac_001_1_ready_only_after_first_claim_answer(  # AC-001.1
    monkeypatch: pytest.MonkeyPatch, harness: Any
) -> None:
    release = threading.Event()
    seen: list[str] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            seen.append(self.path)
            length = int(self.headers.get("content-length") or 0)
            self.rfile.read(length)
            if self.path == "/v1/slots/claim":
                release.wait(20)
                self.send_response(204)
                self.send_header("X-Castline-Reason", "none ready")
            else:
                self.send_response(204)
            self.end_headers()

        def log_message(self, *args: object) -> None:
            return

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("CASTLINE_CONTROL_URL", f"http://127.0.0.1:{server.server_address[1]}")
    try:
        from castline_worker.main import app

        with TestClient(app) as client:
            assert client.get("/health").status_code == 200
            waiting = client.get("/ready")
            assert waiting.status_code == 503
            assert waiting.json() == {"status": "waiting for control"}
            release.set()
            deadline = time.monotonic() + 10
            status = 503
            while time.monotonic() < deadline and status != 200:
                status = client.get("/ready").status_code
                time.sleep(0.05)
            assert status == 200
            assert client.get("/ready").json() == {"status": "ready"}
        assert "/v1/slots/claim" in seen
    finally:
        release.set()
        server.shutdown()


def _dockerfile_lines() -> list[str]:
    text = (ROOT / "Dockerfile").read_text()
    text = re.sub(r"\\\n", " ", text)
    return [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("#")]


def test_ac_001_1_image_pins_one_sdlc_foundry_release() -> None:  # AC-001.1
    version_file = ROOT / "sdlc-foundry.version"
    assert version_file.is_file(), "the pinned release lives in sdlc-foundry.version"
    version = version_file.read_text().strip()
    assert re.fullmatch(r"v?\d+\.\d+\.\d+\S*", version)
    lines = _dockerfile_lines()
    assert any("/app/sdlc-foundry.version" in ln and ln.startswith("COPY") for ln in lines)
    assert any("install-sdlc-foundry.sh" in ln for ln in lines)
    assert (ROOT / "docker" / "install-sdlc-foundry.sh").is_file()


def test_ac_001_1_build_command_is_the_pinned_one(harness: Any) -> None:  # AC-001.1
    from castline_worker import foundry

    assert isinstance(foundry.BUILD_ARGV, tuple)
    assert foundry.BUILD_ARGV
    assert all(isinstance(part, str) and part for part in foundry.BUILD_ARGV)
    assert foundry.BUILD_ARGV[:3] == ("cplat", "dispatch", "build-claim")


# A stand-in for the pinned release's `cplat dispatch build-claim <claim> --out <outcome>`: like the
# real one (dispatch_build_claim.py, dispatch_state.py) it writes --out through a temp file in the
# --out directory plus a rename (so that directory must be writable: /dev is not) and prints an
# `outcome: <path>` line on stdout, which is not the outcome document.
STAND_IN_CPLAT = """#!{python}
import json, os, sys, tempfile

args = sys.argv[1:]
open({argv_log!r}, "w").write(json.dumps(args))
if args[:2] != ["dispatch", "build-claim"]:
    sys.exit(2)
claim_path = args[2]
out = args[args.index("--out") + 1]
claim = json.load(open(claim_path))
doc = {{"schema": 1, "outcome": "done", "admission_value": claim["admission_value"]}}
directory = os.path.dirname(os.path.abspath(out))
if directory == "/dev" or not os.access(directory, os.W_OK):
    print("cannot write the outcome next to " + out, file=sys.stderr)
    sys.exit(3)
fd, tmp = tempfile.mkstemp(dir=directory, prefix=".outcome-")
with os.fdopen(fd, "w") as handle:
    json.dump(doc, handle)
os.replace(tmp, out)
print("outcome: " + out)
"""


def test_ac_001_1_real_build_claim_outcome_is_read_from_a_runtime_file(  # AC-001.1
    harness: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os
    import sys

    from castline_worker.worker import Worker
    from castline_worker.workspace import Workspace

    bin_dir = harness.tmp / "bin"
    bin_dir.mkdir()
    argv_log = harness.tmp / "argv.json"
    cplat = bin_dir / "cplat"
    cplat.write_text(STAND_IN_CPLAT.format(python=sys.executable, argv_log=str(argv_log)))
    cplat.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")

    fake = harness.control()
    # the worker's own default build command, as the image runs it
    worker = Worker(
        settings=harness.settings(),
        control=harness.client(fake),
        workspace=Workspace(harness.worktree, harness.runtime),
        clock=harness.clock,
        sleep=harness.sleep,
        exit=harness.exit,
    )
    code = harness.run(worker)

    assert argv_log.exists(), "the pinned build command was not run"
    args = json.loads(argv_log.read_text())
    out = Path(args[args.index("--out") + 1])
    assert out.parent != Path("/dev"), "--out must be a real file the build can rename into"
    assert out.parent.resolve().is_relative_to(harness.runtime.resolve()), "--out lives in runtime"
    assert code == 0
    assert len(fake.outcomes) == 1
    reported = json.loads(fake.outcomes[0].content)
    assert reported["outcome"] == "done"
    assert reported["admission_value"] == "admission-secret-value"
