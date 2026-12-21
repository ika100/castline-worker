#!/usr/bin/env bash
# token-check (spec 235): warn before a platform token in this repo expires, with the platform's `cplat tokens check`, at the version
# this repo was generated from (`ref:` in .platform-version). Runs from .github/workflows/tokens.yml. Usage: token-check.sh <SECRET>...
# TOKENS_PLATFORM=<dir> uses a local platform checkout (platform development, tests).
set -euo pipefail
ref=$( { sed -n 's/^ref: *//p' .platform-version 2>/dev/null || true; } | head -1)  # no stamp (adopted repo): main
ref=${ref:-main}
dir="${XDG_CACHE_HOME:-$HOME/.cache}/sdlc-foundry-spec-check/$ref"
fetch() {
  rm -rf "$dir" && mkdir -p "$dir"
  git -C "$dir" init -q && git -C "$dir" remote add origin https://github.com/ika100/sdlc-foundry.git
  git -C "$dir" fetch -q --depth 1 origin "$1" && git -C "$dir" checkout -q FETCH_HEAD
}
# a release tag never changes, so its checkout is reused; a branch (main) is fetched every time
if [ -n "${TOKENS_PLATFORM:-}" ]; then
  dir=$TOKENS_PLATFORM
else
  case "$ref" in v[0-9]*) [ -f "$dir/scripts/cplat/cplat.py" ] || fetch "$ref" ;; *) fetch "$ref" ;; esac
fi
if [ ! -f "$dir/scripts/cplat/tokens.py" ]; then
  msg="token check: platform $ref has no token check (spec 235); run /platform:update"
  echo "$msg"
  if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then echo "$msg" >> "$GITHUB_STEP_SUMMARY"; fi
  exit 0
fi
args=()
for secret in "$@"; do args+=(--secret "$secret"); done
exec uv run --quiet "$dir/scripts/cplat/cplat.py" tokens check --repo-dir . "${args[@]}"
