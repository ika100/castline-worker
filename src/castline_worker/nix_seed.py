"""Give every unit a clean, writable /nix from the image's store, at every container start.

devbox (which sdlc-foundry's `cplat quiet` runs) writes to the Nix store on every `devbox run`, and
the root file system is read-only, so /nix is a volume (an emptyDir in castline-gitops). The image
carries a garbage-collected store with the platform template's toolchain at /opt/nix-seed, so a
typical line repo needs no package download. The volume outlives the container, and the next unit
runs what is in /nix with its own token, so nothing an earlier unit left there may survive.

A full copy is 216,000 files (3.4 GB) and kept the disk of a small server busy for minutes after
every unit. So most of it is not copied:

- programs and libraries become links to the image's store, which no unit can change;
- Nix refuses links for its build recipes (.drv) and for sources, so those are real files. The few
  large sources (nixpkgs) stay in /nix from one container to the next, but only while they are
  byte for byte the image's: `digests.json`, written when the image is built, holds their digests;
- everything else, Nix's database included, is removed and copied anew.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import subprocess  # nosec B404 - fixed argv, no shell
import sys
import time
from pathlib import Path
from typing import Literal

import structlog

from castline_worker.trees import remove_tree, remove_tree_contents

log = structlog.get_logger()

NIX = Path("/nix")
SEED = Path("/opt/nix-seed")
HOME_SEED = Path("/opt/nix-home-seed")
DIGESTS = "digests.json"
LARGE_SOURCE_FILES = 1000
COPIED = (".drv", "-source")  # Nix refuses these as links

Status = Literal["seeded", "no-seed", "not-writable", "failed"]


def tree_digest(tree: Path) -> str:
    """One digest over every name, type, mode, link target and content below `tree`.

    Links are never followed; OSError or ValueError when something cannot be read or is no file,
    directory or link (a planted FIFO would block the reader for ever).
    """
    digest = hashlib.sha256()

    def add(*parts: bytes) -> None:
        for part in parts:
            digest.update(len(part).to_bytes(8, "big"))
            digest.update(part)

    def visit(path: Path, name: bytes) -> None:
        info = path.lstat()
        mode = oct(stat.S_IMODE(info.st_mode)).encode()
        if stat.S_ISLNK(info.st_mode):
            add(b"link", name, os.fsencode(path.readlink()))
        elif stat.S_ISREG(info.st_mode):
            add(b"file", name, mode, path.read_bytes())
        elif stat.S_ISDIR(info.st_mode):
            children = sorted(path.iterdir())
            add(b"dir", name, mode, str(len(children)).encode())
            for child in children:
                visit(child, os.fsencode(child.name))
        else:
            raise ValueError(f"{path} is neither a file, a directory nor a link")

    visit(tree, b"")
    return digest.hexdigest()


def write_digests(source: Path = SEED) -> dict[str, str]:
    """Image build: record the digest of every large source in the seed."""
    digests = {}
    for tree in sorted((source / "store").glob("*-source")):
        if tree.is_dir() and not tree.is_symlink():
            files = sum(len(names) for _, _, names in os.walk(tree))
            if files >= LARGE_SOURCE_FILES:
                digests[tree.name] = tree_digest(tree)
    (source / DIGESTS).write_text(json.dumps(digests, indent=1) + "\n")
    return digests


def _unchanged(tree: Path, digest: str) -> bool:
    try:
        return tree_digest(tree) == digest
    except (OSError, ValueError, RecursionError):
        return False


def _clean(nix: Path, digests: dict[str, str]) -> set[str]:
    """Remove everything from `nix` but the large sources that are still the image's."""
    store = nix / "store"
    if store.is_symlink() or not store.is_dir():
        remove_tree_contents(nix)
        return set()
    store.chmod(stat.S_IRWXU | stat.S_IRGRP | stat.S_IXGRP | stat.S_IROTH | stat.S_IXOTH)
    kept = {name for name, digest in digests.items() if _unchanged(store / name, digest)}
    for entry in list(nix.iterdir()):
        if entry.name != "store":
            remove_tree(entry)
    for entry in list(store.iterdir()):
        if entry.name not in kept:
            remove_tree(entry)
    return kept


def _copy(paths: list[Path], target: Path) -> bool:
    if not paths:
        return True
    cp = shutil.which("cp") or "/bin/cp"
    done = subprocess.run(  # noqa: S603  # nosec B603 - fixed argv, no shell
        [cp, "-a", *map(str, paths), f"{target}/"], capture_output=True, text=True, check=False
    )
    if done.returncode != 0:
        log.error("nix_seed_failed", error=done.stderr.strip()[-300:])
    return done.returncode == 0


def seed(nix: Path = NIX, source: Path = SEED) -> Status:
    """Make `nix` the image's store again, with links for what no unit can change.

    Raises OSError when an earlier unit's files cannot be removed: the worker then claims
    nothing.
    """
    if not (source / "store").is_dir():
        return "no-seed"
    if not nix.is_dir() or not os.access(nix, os.W_OK):
        log.warning("nix_not_writable", path=str(nix))
        return "not-writable"
    started = time.monotonic()
    recorded = source / DIGESTS
    digests: dict[str, str] = json.loads(recorded.read_text()) if recorded.is_file() else {}
    kept = _clean(nix, digests)
    store = nix / "store"
    store.mkdir(exist_ok=True)
    copies = []
    for entry in sorted((source / "store").iterdir()):
        if entry.name in kept:
            continue
        if entry.name == ".links":  # Nix's own index of equal files; it may start empty
            (store / entry.name).mkdir()
        elif entry.name.endswith(COPIED):
            copies.append(entry)
        else:
            (store / entry.name).symlink_to(entry)
    others = [entry for entry in sorted(source.iterdir()) if entry.name not in ("store", DIGESTS)]
    if not (_copy(copies, store) and _copy(others, nix)):
        return "failed"
    log.info(
        "nix_seeded",
        path=str(nix),
        sources_kept=len(kept),
        sources_copied=len(digests) - len(kept),
        seconds=round(time.monotonic() - started, 1),
    )
    return "seeded"


def copy_home_cache(home: Path, source: Path = HOME_SEED) -> None:
    """Give a build home the image's Nix fetch cache and nix.conf (which keeps the cache valid),
    so devbox downloads neither nixpkgs nor its own flake again."""
    if not (source / ".cache").is_dir() or (home / ".cache" / "nix").exists():
        return
    shutil.copytree(source, home, symlinks=True, dirs_exist_ok=True)


if __name__ == "__main__":  # image build: python -m castline_worker.nix_seed
    recorded_digests = write_digests()
    print(f"{len(recorded_digests)} large sources recorded")
    sys.exit(0 if recorded_digests else 1)
