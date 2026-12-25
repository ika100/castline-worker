"""AC-001.6 (guard): the image runs as uid 10001 and bakes no credentials."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _dockerfile_lines() -> list[str]:
    text = re.sub(r"\\\n", " ", (ROOT / "Dockerfile").read_text())
    return [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.startswith("#")]


def test_ac_001_6_image_runs_as_uid_10001_and_never_root_afterwards() -> None:  # AC-001.6
    users = [ln for ln in _dockerfile_lines() if ln.upper().startswith("USER ")]
    assert users, "the image sets a user"
    assert users[-1].split()[1].split(":")[0] == "10001"
    # the last stage never switches back to root after setting uid 10001
    final = users[-1]
    index = _dockerfile_lines().index(final)
    later = _dockerfile_lines()[index:]
    assert not [ln for ln in later if re.match(r"USER\s+(root|0)\b", ln, re.I)]
    from_lines = [i for i, ln in enumerate(_dockerfile_lines()) if ln.upper().startswith("FROM ")]
    assert index > from_lines[-1], "USER is set in the final stage"


def test_ac_001_6_image_does_not_bake_credentials_or_service_account() -> None:  # AC-001.6
    text = (ROOT / "Dockerfile").read_text()
    assert "serviceaccount" not in text
    assert not re.search(r"^\s*ENV\s+.*(TOKEN|SECRET|PASSWORD|KUBECONFIG)=", text, re.M)
