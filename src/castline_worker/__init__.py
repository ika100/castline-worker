"""Worker: one slot of pinned sdlc-foundry that pulls its next unit from control."""

from importlib.metadata import version

__version__ = version("castline-worker")  # the one version is in pyproject.toml (spec 138)
