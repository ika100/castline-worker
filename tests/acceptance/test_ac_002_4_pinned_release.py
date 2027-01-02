"""AC-002.4: the image runs, and reports, the one release control pins: v6.3.0 (assumption A1)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[2]
PINNED = "v6.3.0"


def _dockerfile_lines() -> list[str]:
    text = re.sub(r"\\\n", " ", (ROOT / "Dockerfile").read_text())
    return [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("#")]


def test_ac_002_4_pin_file_holds_v6_3_0_and_is_the_only_source(harness: Any) -> None:  # AC-002.4
    assert (ROOT / "sdlc-foundry.version").read_text().strip() == PINNED
    # the worker reports the content of the file the image carries at /app
    harness.monkeypatch.delenv("CASTLINE_SDLC_FOUNDRY_VERSION_FILE")
    assert harness.settings().sdlc_foundry_version_file == Path("/app/sdlc-foundry.version")
    # the image takes the release only from that file
    lines = _dockerfile_lines()
    copies = [ln for ln in lines if ln.startswith("COPY") and "sdlc-foundry.version" in ln]
    assert copies and all("/app/sdlc-foundry.version" in ln for ln in copies)
    installs = [ln for ln in lines if "install-sdlc-foundry.sh" in ln and ln.startswith("RUN")]
    assert installs and all("/app/sdlc-foundry.version" in ln for ln in installs)
    # no second place names a release: neither the Dockerfile nor the install script
    for path in (ROOT / "Dockerfile", ROOT / "docker" / "install-sdlc-foundry.sh"):
        assert not re.search(r"\bv6\.\d+\.\d+\b", path.read_text()), f"{path.name} pins a release"


def test_ac_002_4_worker_reports_the_pinned_release(harness: Any) -> None:  # AC-002.4
    from castline_worker import checks

    pin = ROOT / "sdlc-foundry.version"
    harness.monkeypatch.setenv("CASTLINE_SDLC_FOUNDRY_VERSION_FILE", str(pin))
    report = checks.run_checks(
        harness.settings(), transport=httpx.MockTransport(lambda r: httpx.Response(200))
    )
    assert report.sdlc_foundry_version == PINNED
