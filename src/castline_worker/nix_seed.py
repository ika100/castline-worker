"""Refill the pod's writable /nix from the store the image carries at every container start.

devbox (which sdlc-foundry's `cplat quiet` runs) writes to the Nix store on every `devbox run`, and
the root file system is read-only, so /nix is a volume (an emptyDir in castline-gitops). The image
carries a garbage-collected store with the platform template's toolchain at /opt/nix-seed; it is
copied into /nix before the build, so a typical line repo needs no package download. The volume
outlives the container, so what an earlier unit left in it is removed first: the next unit runs the
binaries in /nix with its own token.
"""

from __future__ import annotations

import os
import shutil
import subprocess  # nosec B404 - fixed argv, no shell
from pathlib import Path
from typing import Literal

import structlog

from castline_worker.trees import remove_tree_contents

log = structlog.get_logger()

NIX = Path("/nix")
SEED = Path("/opt/nix-seed")
HOME_SEED = Path("/opt/nix-home-seed")

Status = Literal["seeded", "no-seed", "not-writable", "failed"]


def seed(nix: Path = NIX, source: Path = SEED) -> Status:
    """Empty `nix` and copy `source` into it.

    Raises OSError when an earlier unit's files cannot be removed: the worker then claims
    nothing.
    """
    if not (source / "store").is_dir():
        return "no-seed"
    if not nix.is_dir() or not os.access(nix, os.W_OK):
        log.warning("nix_not_writable", path=str(nix))
        return "not-writable"
    remove_tree_contents(nix)
    cp = shutil.which("cp") or "/bin/cp"
    # Entry by entry: copying `source/.` would also set the mode and times of /nix itself, which
    # belongs to root on an emptyDir, and report a complete copy as failed.
    entries = [str(entry) for entry in sorted(source.iterdir())]
    done = subprocess.run(  # noqa: S603  # nosec B603 - fixed argv, no shell
        [cp, "-a", *entries, f"{nix}/"], capture_output=True, text=True, check=False
    )
    if done.returncode != 0:
        log.error("nix_seed_failed", error=done.stderr.strip()[-300:])
        return "failed"
    log.info("nix_seeded", path=str(nix))
    return "seeded"


def copy_home_cache(home: Path, source: Path = HOME_SEED) -> None:
    """Give a build home the image's Nix fetch cache and nix.conf (which keeps the cache valid),
    so devbox downloads neither nixpkgs nor its own flake again."""
    if not (source / ".cache").is_dir() or (home / ".cache" / "nix").exists():
        return
    shutil.copytree(source, home, symlinks=True, dirs_exist_ok=True)
