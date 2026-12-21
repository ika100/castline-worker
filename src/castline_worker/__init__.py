"""Worker: one slot of pinned sdlc-foundry, own worktree and token, pulls its next unit from control"""

from importlib.metadata import version

__version__ = version("castline-worker")  # the one version is in pyproject.toml (spec 138)
