"""nix_seed: refill a writable /nix from the image's seed store at every start."""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path

import pytest

from castline_worker import nix_seed


def _seed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch | None = None) -> Path:
    """A store with a program, a build recipe, a small and (with monkeypatch) a large source."""
    source = tmp_path / "seed"
    store = source / "store"
    (store / "abc-python").mkdir(parents=True)
    (store / "abc-python" / "bin").write_text("x")
    (store / "def-python.drv").write_text("recipe")
    (store / "small-source").mkdir()
    (store / "small-source" / "flake.nix").write_text("small")
    (store / ".links").mkdir()
    (store / ".links" / "hash").write_text("x")
    (source / "var" / "nix" / "db").mkdir(parents=True)
    (source / "var" / "nix" / "db" / "db.sqlite").write_text("db")
    if monkeypatch is not None:
        monkeypatch.setattr(nix_seed, "LARGE_SOURCE_FILES", 3)
        large = store / "large-source"
        (large / "pkgs").mkdir(parents=True)
        for name in ("a.nix", "b.nix", "run.sh"):
            (large / "pkgs" / name).write_text(name)
        (large / "pkgs" / "run.sh").chmod(0o555)
        (large / "link").symlink_to("pkgs/a.nix")
        assert list(nix_seed.write_digests(source)) == ["large-source"]
    return source


def _nix(tmp_path: Path) -> Path:
    nix = tmp_path / "nix"
    nix.mkdir()
    return nix


def test_programs_are_links_and_what_nix_reads_itself_is_copied(tmp_path: Path) -> None:
    nix, source = _nix(tmp_path), _seed(tmp_path)
    assert nix_seed.seed(nix, source) == "seeded"
    program = nix / "store" / "abc-python"
    assert program.is_symlink() and (program / "bin").read_text() == "x"
    for name in ("def-python.drv", "small-source"):
        assert (nix / "store" / name).exists() and not (nix / "store" / name).is_symlink()
    assert list((nix / "store" / ".links").iterdir()) == []
    assert (nix / "var" / "nix" / "db" / "db.sqlite").read_text() == "db"
    assert not (nix / nix_seed.DIGESTS).exists()


def test_the_mount_point_itself_is_left_alone(tmp_path: Path) -> None:
    # On an emptyDir /nix belongs to root: setting its mode or times fails.
    nix, source = _nix(tmp_path), _seed(tmp_path)
    nix.chmod(0o777)
    source.chmod(0o755)
    assert nix_seed.seed(nix, source) == "seeded"
    assert nix.stat().st_mode & 0o777 == 0o777


def test_a_unit_leaves_nothing_in_nix_for_the_next(tmp_path: Path) -> None:
    nix, source = _nix(tmp_path), _seed(tmp_path)
    nix_seed.seed(nix, source)
    store = nix / "store"
    (store / "abc-python").unlink()  # a unit replaces the link with a program of its own
    (store / "abc-python").mkdir()
    (store / "abc-python" / "bin").write_text("planted")
    (store / "def-python.drv").write_text("planted")
    (nix / "var" / "nix" / "db" / "db.sqlite").write_text("planted")
    (nix / "planted").write_text("planted")
    extra = store / "evil"
    extra.mkdir()
    (extra / "git").write_text("planted")
    extra.chmod(0o555)  # Nix makes store paths read-only
    assert nix_seed.seed(nix, source) == "seeded"
    assert (store / "abc-python").is_symlink()
    assert (store / "abc-python" / "bin").read_text() == "x"
    assert (store / "def-python.drv").read_text() == "recipe"
    assert (nix / "var" / "nix" / "db" / "db.sqlite").read_text() == "db"
    assert not extra.exists() and not (nix / "planted").exists()


def test_an_unchanged_large_source_is_not_written_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    nix, source = _nix(tmp_path), _seed(tmp_path, monkeypatch)
    nix_seed.seed(nix, source)
    file = nix / "store" / "large-source" / "pkgs" / "a.nix"
    before = file.stat()
    assert nix_seed.seed(nix, source) == "seeded"
    assert (file.stat().st_ino, file.stat().st_ctime_ns) == (before.st_ino, before.st_ctime_ns)


def _change(file: Path) -> None:
    times = file.stat()
    file.write_text("A.nix")  # same length, same times: only the content tells
    os.utime(file, ns=(times.st_atime_ns, times.st_mtime_ns))


def _swap_tree(file: Path) -> None:
    tree = file.parent.parent
    tree.rename(tree.parent.parent / "elsewhere")
    tree.symlink_to(tree.parent.parent / "elsewhere")


def _swap_store(file: Path) -> None:
    store = file.parent.parent.parent
    store.rename(store.parent / "elsewhere")
    store.symlink_to(store.parent / "elsewhere")


@pytest.mark.parametrize(
    "tamper",
    [
        _change,
        _swap_tree,
        _swap_store,
        lambda f: f.unlink(),
        lambda f: f.chmod(0o755),
        lambda f: (f.parent / "new.nix").write_text("planted"),
        lambda f: (f.parent / "new-dir").mkdir(),
        lambda f: f.rename(f.parent / "c.nix"),
        lambda f: (f.unlink(), f.symlink_to("b.nix")),
        lambda f: (f.unlink(), os.mkfifo(f)),
        lambda f: f.chmod(0),
        lambda f: f.parent.chmod(0),
    ],
)
def test_a_changed_large_source_is_replaced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tamper: Callable[[Path], object]
) -> None:
    nix, source = _nix(tmp_path), _seed(tmp_path, monkeypatch)
    nix_seed.seed(nix, source)
    tamper(nix / "store" / "large-source" / "pkgs" / "a.nix")
    assert nix_seed.seed(nix, source) == "seeded"
    store = nix / "store"
    assert not store.is_symlink() and not (store / "large-source").is_symlink()
    assert nix_seed.tree_digest(store / "large-source") == nix_seed.tree_digest(
        source / "store" / "large-source"
    )
    assert sorted(p.name for p in nix.iterdir()) == ["store", "var"]


def test_a_copy_that_fails_is_reported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(nix_seed.shutil, "which", lambda _name: "/usr/bin/false")
    assert nix_seed.seed(_nix(tmp_path), _seed(tmp_path)) == "failed"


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
