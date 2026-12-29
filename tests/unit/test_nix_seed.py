"""nix_seed: refill a writable /nix from the image's seed store at every start."""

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


def test_the_mount_point_itself_is_left_alone(tmp_path: Path) -> None:
    # On an emptyDir /nix belongs to root: setting its mode or times fails.
    nix = tmp_path / "nix"
    nix.mkdir()
    nix.chmod(0o777)
    source = _seed(tmp_path)
    source.chmod(0o755)
    assert nix_seed.seed(nix, source) == "seeded"
    assert nix.stat().st_mode & 0o777 == 0o777


def test_a_unit_leaves_nothing_in_nix_for_the_next(tmp_path: Path) -> None:
    nix = tmp_path / "nix"
    nix.mkdir()
    source = _seed(tmp_path)
    nix_seed.seed(nix, source)
    tool = nix / "store" / "abc-python" / "bin"
    tool.write_text("planted")
    extra = nix / "store" / "evil"
    extra.mkdir()
    (extra / "git").write_text("planted")
    extra.chmod(0o555)  # Nix makes store paths read-only
    assert nix_seed.seed(nix, source) == "seeded"
    assert tool.read_text() == "x"
    assert not extra.exists()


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
