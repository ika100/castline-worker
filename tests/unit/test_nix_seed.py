"""nix_seed: fill a writable /nix from the image's seed store once; never raise."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from castline_worker import nix_seed


def _seed(tmp_path: Path) -> Path:
    source = tmp_path / "seed"
    (source / "store" / "abc-python").mkdir(parents=True)
    (source / "store" / "abc-python" / "bin").write_text("x")
    (source / "var" / "nix" / "db").mkdir(parents=True)
    return source


def test_seeds_an_empty_writable_nix(tmp_path: Path) -> None:
    nix = tmp_path / "nix"
    nix.mkdir()
    source = _seed(tmp_path)
    assert nix_seed.seed(nix, source) == "seeded"
    assert (nix / "store" / "abc-python" / "bin").read_text() == "x"
    assert (nix / "var" / "nix" / "db").is_dir()
    assert nix_seed.seed(nix, source) == "ready"


def test_without_a_seed_nothing_happens(tmp_path: Path) -> None:
    nix = tmp_path / "nix"
    nix.mkdir()
    assert nix_seed.seed(nix, tmp_path / "none") == "no-seed"
    assert list(nix.iterdir()) == []


@pytest.mark.skipif(os.getuid() == 0, reason="root can write a read-only directory")
def test_read_only_nix_is_reported_not_raised(tmp_path: Path) -> None:
    nix = tmp_path / "nix"
    nix.mkdir()
    nix.chmod(0o555)
    try:
        assert nix_seed.seed(nix, _seed(tmp_path)) == "not-writable"
    finally:
        nix.chmod(0o755)


def test_home_cache_is_copied_once(tmp_path: Path) -> None:
    source = tmp_path / "home-seed"
    (source / ".cache" / "nix").mkdir(parents=True)
    (source / ".cache" / "nix" / "fetcher.sqlite").write_text("db")
    (source / ".config" / "nix").mkdir(parents=True)
    (source / ".config" / "nix" / "nix.conf").write_text("tarball-ttl = 1")
    home = tmp_path / "home"
    home.mkdir()
    nix_seed.copy_home_cache(home, source)
    assert (home / ".cache" / "nix" / "fetcher.sqlite").read_text() == "db"
    assert (home / ".config" / "nix" / "nix.conf").read_text() == "tarball-ttl = 1"
    (home / ".cache" / "nix" / "fetcher.sqlite").write_text("changed")
    nix_seed.copy_home_cache(home, source)
    assert (home / ".cache" / "nix" / "fetcher.sqlite").read_text() == "changed"


def test_home_cache_without_a_seed(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    nix_seed.copy_home_cache(home, tmp_path / "none")
    assert not (home / ".cache").exists()
