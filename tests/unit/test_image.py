"""The Dockerfile keeps the pinned sdlc-foundry, uid 10001, no nonessential traffic."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _lines() -> list[str]:
    text = re.sub(r"\\\n", " ", (ROOT / "Dockerfile").read_text())
    return [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("#")]


def test_final_user_is_10001_and_root_never_follows() -> None:
    lines = _lines()
    users = [i for i, ln in enumerate(lines) if ln.upper().startswith("USER ")]
    assert users
    assert lines[users[-1]].split()[1] == "10001:10001"
    assert not [ln for ln in lines[users[-1] :] if re.match(r"USER\s+(root|0)\b", ln, re.I)]


def test_nonessential_traffic_is_disabled() -> None:
    env = [ln for ln in _lines() if ln.upper().startswith("ENV ")]
    assert any("CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1" in ln for ln in env)


def test_version_file_is_copied_and_installed() -> None:
    lines = _lines()
    assert any(
        ln.startswith("COPY") and "sdlc-foundry.version" in ln and "/app/sdlc-foundry.version" in ln
        for ln in lines
    )
    assert any("install-sdlc-foundry.sh /app/sdlc-foundry.version" in ln for ln in lines)
    assert re.fullmatch(r"v?\d+\.\d+\.\d+", (ROOT / "sdlc-foundry.version").read_text().strip())


def test_runtime_has_git_and_the_claude_cli() -> None:
    lines = _lines()
    assert any("apt-get install" in ln and " git " in f" {ln} " for ln in lines)
    assert any("@anthropic-ai/claude-code@" in ln for ln in lines)
    assert any(ln.startswith("EXPOSE 8080") for ln in lines)
    assert any(ln.startswith("HEALTHCHECK") for ln in lines)


def test_runtime_has_gh_for_the_build_command() -> None:
    lines = _lines()
    assert any(ln.startswith("COPY --from=gh-cli") and "/usr/local/bin/gh" in ln for ln in lines)


def test_fake_model_is_shipped_off_path() -> None:
    lines = _lines()
    copy = [ln for ln in lines if ln.startswith("COPY") and "docker/fake-model/claude" in ln]
    assert copy and copy[0].endswith("/app/fake-model/claude")
    env = " ".join(ln for ln in lines if ln.upper().startswith("ENV "))
    assert "fake-model" not in env


def test_runtime_has_devbox_and_the_nix_seed() -> None:
    lines = _lines()
    nix_copies = [ln for ln in lines if ln.startswith("COPY --from=nix")]
    assert any(ln.endswith("/usr/local/bin/devbox") for ln in nix_copies)
    assert any(ln.startswith("COPY --from=nix") and ln.endswith("/opt/nix-seed") for ln in lines)
    # /nix is mostly links to the seed, so no unit (uid 10001) may own it, and the digests of the
    # large sources are taken from exactly what the image carries
    assert "COPY --from=nix --chown=0:0 /nix /opt/nix-seed" in lines
    digests = [i for i, ln in enumerate(lines) if "python -m castline_worker.nix_seed" in ln]
    assert digests and digests[0] > lines.index("COPY --from=nix --chown=0:0 /nix /opt/nix-seed")
    assert any("DEVBOX_VERSION=" in ln for ln in lines)
    assert any("NIX_VERSION=" in ln for ln in lines)
    assert sum("sha256sum -c" in ln for ln in lines) >= 2  # both downloads are verified
    # the release tag's commit is pinned: the build never asks GitHub's rate-limited API for it
    assert any(re.fullmatch(r"ARG DEVBOX_COMMIT=[0-9a-f]{40}", ln) for ln in lines)
    assert any("pin-devbox-ref.sh $DEVBOX_VERSION" in ln for ln in lines)
    seed = ROOT / "docker" / "devbox-seed"
    assert (seed / "devbox.json").is_file() and (seed / "devbox.lock").is_file()


def test_devbox_never_replaces_itself() -> None:
    lines = _lines()
    assert lines[0].startswith("ARG DEVBOX_VERSION=")  # one version for both stages
    held = "ENV DEVBOX_USE_VERSION=$DEVBOX_VERSION"
    stages = [i for i, ln in enumerate(lines) if ln.startswith("FROM ")]
    for name in ("nix", "runtime"):
        start = next(i for i in stages if lines[i].endswith(f" AS {name}"))
        end = next((i for i in stages if i > start), len(lines))
        stage = lines[start:end]
        assert held in stage and "ARG DEVBOX_VERSION" in stage[: stage.index(held)]


def test_the_example_keys_of_nixpkgs_are_taken_out() -> None:
    # the release scan blocks private keys in the image, and only the tag's build enforces it
    steps = [ln for ln in _lines() if ln.startswith("RUN") and '/nix/store/*-source/"$file"' in ln]
    assert len(steps) == 1
    for name in ("ssh_host_ed25519_key", "ipa-priv-key.pem", "openssl-streams-cert.patch"):
        assert name in steps[0]
