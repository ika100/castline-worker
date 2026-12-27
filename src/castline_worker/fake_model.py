"""Test-only fake model: the install e2e builds a real unit without calling Claude.

`CASTLINE_FAKE_MODEL=1` alone does nothing: the worker honours it only for a claim whose repo is
named by `CASTLINE_FAKE_MODEL_ACK`, so a stray variable in production never swaps the model. When
honoured, the directory holding the fake `claude` (docker/fake-model/claude, shipped in the image
at /app/fake-model, not on PATH) goes first on the PATH of the build command only; the worker
process itself, its checks and every other command keep the real PATH.
"""

from __future__ import annotations

import structlog

from castline_worker.config import Settings
from castline_worker.models import Claim

log = structlog.get_logger()


def announce(settings: Settings) -> None:
    """One warning at startup while the switch is set, so it is never on unnoticed."""
    if settings.fake_model:
        log.warning("fake_model_on", ack=settings.fake_model_ack or None)


def honoured(settings: Settings, claim: Claim) -> bool:
    """True only when the switch is on and its acknowledgement names this claim's repo."""
    ack = (settings.fake_model_ack or "").strip()
    return settings.fake_model and ack != "" and ack == claim.repo


def build_env(settings: Settings, claim: Claim, env: dict[str, str]) -> dict[str, str]:
    """The build command's environment, with the fake `claude` first on PATH when honoured."""
    if not settings.fake_model:
        return env
    if not honoured(settings, claim):
        log.warning(
            "fake_model_refused",
            claim_id=claim.claim_id,
            reason="CASTLINE_FAKE_MODEL_ACK does not name the claim's repo",
        )
        return env
    log.warning("fake_model_used", claim_id=claim.claim_id, repo=claim.repo)
    return {**env, "PATH": f"{settings.fake_model_dir}:{env.get('PATH', '')}"}
