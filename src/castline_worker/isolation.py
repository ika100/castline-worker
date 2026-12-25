"""Startup isolation guard (AC-001.10): names of violations, never values."""

from __future__ import annotations

import fnmatch
from collections.abc import Mapping
from pathlib import Path

SA_TOKEN_DIR = Path("/var/run/secrets/kubernetes.io/serviceaccount")

FORBIDDEN_PATTERNS: tuple[str, ...] = (
    "KUBECONFIG",
    "GH_TOKEN",
    "GITHUB_TOKEN",
    "GITHUB_APP_PRIVATE_KEY",
    "CASTLINE_GITHUB_APP_KEY",
    "KUBE_TOKEN",
    "*RUN_STORE*",
    "*NOTIFY*",
    "*NOTIFICATION*",
    "*WEBHOOK*",
    "SLACK_*",
    "SMTP_*",
    "AWS_*",
)


def violations(env: Mapping[str, str], uid: int, sa_token_dir: Path = SA_TOKEN_DIR) -> list[str]:
    found: list[str] = []
    if uid == 0:
        found.append("running as root (uid 0)")
    if sa_token_dir.exists():
        found.append(f"service-account token directory present: {sa_token_dir}")
    for name in sorted(env):
        if any(fnmatch.fnmatchcase(name, pattern) for pattern in FORBIDDEN_PATTERNS):
            found.append(f"forbidden credential variable set: {name}")
    return found
