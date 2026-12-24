"""AC-001.7: every outbound call goes through HTTPS_PROXY; nonessential traffic is off."""

from __future__ import annotations

import re
import socketserver
import threading
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]


class _ProxyHandler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        line = self.rfile.readline().decode("latin-1").strip()
        self.server.seen.append(line)  # type: ignore[attr-defined]
        while self.rfile.readline().strip():
            pass
        self.wfile.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")


class _RecordingProxy:
    def __enter__(self) -> _RecordingProxy:
        self.server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), _ProxyHandler)
        self.server.daemon_threads = True
        self.server.seen = []  # type: ignore[attr-defined]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        return self

    def __exit__(self, *exc: object) -> None:
        self.server.shutdown()
        self.server.server_close()

    @property
    def seen(self) -> list[str]:
        return list(self.server.seen)  # type: ignore[attr-defined]


def test_ac_001_7_image_disables_nonessential_traffic() -> None:  # AC-001.7
    text = re.sub(r"\\\n", " ", (ROOT / "Dockerfile").read_text())
    env_lines = [ln for ln in text.splitlines() if ln.strip().upper().startswith("ENV ")]
    assert any("CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1" in ln for ln in env_lines)


def test_ac_001_7_build_env_routes_through_the_proxy_and_disables_telemetry(  # AC-001.7
    harness: Any,
) -> None:
    from castline_worker.workspace import Workspace

    env = Workspace(harness.worktree, harness.runtime).build_env(harness.settings())
    assert env["HTTPS_PROXY"] == "http://127.0.0.1:9"
    assert env["HTTP_PROXY"] == env["HTTPS_PROXY"]
    assert env["NO_PROXY"] == "castline-control,localhost,127.0.0.1"
    assert env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] == "1"
    assert env["GIT_TERMINAL_PROMPT"] == "0"


def test_ac_001_7_pod_checks_reach_hosts_only_through_the_proxy(  # AC-001.7
    harness: Any,
) -> None:
    from castline_worker import checks

    with _RecordingProxy() as proxy:
        harness.monkeypatch.setenv("HTTPS_PROXY", proxy.url)
        report = checks.run_checks(harness.settings())
        seen = proxy.seen
    targets = " ".join(seen)
    assert "api.anthropic.com:443" in targets
    assert "github.com:443" in targets
    by_name = {c.name: c for c in report.checks}
    assert by_name["proxy_anthropic"].status == "fail"  # the proxy refused: not ok, not direct
    assert by_name["proxy_github"].status == "fail"
    for name in ("proxy_anthropic", "proxy_github"):
        fix = by_name[name].fix
        assert fix and "\n" not in fix and len(fix) <= 200


def test_ac_001_7_worker_traffic_is_control_and_proxy_only(  # AC-001.7
    harness: Any, outcome_build: list[str]
) -> None:
    fake = harness.control()
    assert harness.run(harness.worker(fake, outcome_build)) == 0
    assert {r.url.host for r in fake.requests} == {"castline-control"}
    assert not [r for r in fake.requests if "castline.dev" in str(r.url)]
