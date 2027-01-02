"""Pod-local checks reported to control: Claude credential and egress through the proxy."""

from __future__ import annotations

from datetime import datetime

import httpx

from castline_worker.config import Settings
from castline_worker.models import Check, ChecksReport

HOSTS: tuple[tuple[str, str], ...] = (
    ("proxy_anthropic", "https://api.anthropic.com/"),
    ("proxy_github", "https://github.com/"),
)
TIMEOUT_SECONDS = 10


def _auth_mode_check(settings: Settings) -> Check:
    if settings.claude_auth_mode is not None:
        return Check(name="claude_auth_mode", status="ok", fix=None)
    why = "it is missing" if not (settings.claude_auth or "").strip() else "its value is neither"
    return Check(
        name="claude_auth_mode",
        status="fail",
        fix=f"set CASTLINE_CLAUDE_AUTH to subscription or api-key ({why})",
    )


def _credential_check(settings: Settings) -> Check:
    mode = settings.claude_auth_mode
    if mode is None:
        return Check(
            name="claude_credential",
            status="fail",
            fix="set CASTLINE_CLAUDE_AUTH first: it decides which Claude credential is used",
        )
    secret = settings.claude_credential()
    if secret is not None and secret.get_secret_value():
        return Check(name="claude_credential", status="ok", fix=None)
    variable = "ANTHROPIC_API_KEY" if mode == "api-key" else "CLAUDE_CODE_OAUTH_TOKEN"
    return Check(
        name="claude_credential",
        status="fail",
        fix=f"set {variable} in the castline-claude secret (CASTLINE_CLAUDE_AUTH={mode})",
    )


def _proxy_check(
    name: str, url: str, settings: Settings, transport: httpx.BaseTransport | None
) -> Check:
    host = httpx.URL(url).host
    if not settings.https_proxy:
        return Check(
            name=name, status="fail", fix=f"set HTTPS_PROXY: {host} is reachable only through it"
        )
    try:
        # trust_env=False: only the explicit proxy, never a direct connection. A given
        # transport (tests) replaces the network, so the proxy is not passed with it.
        with httpx.Client(
            proxy=None if transport else settings.https_proxy,
            trust_env=False,
            timeout=TIMEOUT_SECONDS,
            transport=transport,
        ) as client:
            client.head(url)
    except httpx.HTTPError as exc:
        reason = type(exc).__name__
        return Check(
            name=name,
            status="fail",
            fix=f"check HTTPS_PROXY ({settings.https_proxy}) allows {host}:443 ({reason})"[:200],
        )
    return Check(name=name, status="ok", fix=None)


def _expires_at(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw.strip())
    except ValueError:
        return None


def _version(settings: Settings) -> str:
    try:
        text = settings.sdlc_foundry_version_file.read_text().strip()
    except OSError:
        text = ""
    return text or "unknown"


def run_checks(settings: Settings, transport: httpx.BaseTransport | None = None) -> ChecksReport:
    checks = [_auth_mode_check(settings), _credential_check(settings)]
    checks.extend(_proxy_check(name, url, settings, transport) for name, url in HOSTS)
    return ChecksReport(
        sdlc_foundry_version=_version(settings),
        checks=checks,
        claude_credential_expires_at=_expires_at(settings.claude_credential_expires_at),
    )
