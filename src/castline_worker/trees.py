"""Remove what an earlier unit left in a directory that outlives the container."""

from __future__ import annotations

import os
import stat
from pathlib import Path


def remove_tree_contents(directory: Path) -> None:
    """Delete everything below `directory`; symlinks are unlinked, never followed."""
    with os.scandir(directory) as it:
        entries = list(it)
    for entry in entries:
        path = Path(entry.path)
        if entry.is_symlink() or not entry.is_dir(follow_symlinks=False):
            try:
                path.unlink()
            except PermissionError:
                directory.chmod(stat.S_IRWXU)
                path.unlink()
            continue
        path.chmod(stat.S_IRWXU)
        remove_tree_contents(path)
        path.rmdir()


def remove_tree(path: Path) -> None:
    """Delete `path` itself, whatever it is; a symlink is unlinked, never followed."""
    if path.is_symlink() or not path.is_dir():
        path.unlink()
        return
    path.chmod(stat.S_IRWXU)
    remove_tree_contents(path)
    path.rmdir()
