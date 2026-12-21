#!/usr/bin/env bash
# app-token (spec 242): mint a short-lived GitHub App token for a CI step, with the platform's `cplat platform app token`, at the version
# this repo was generated from (`ref:` in .platform-version). Usage: app-token.sh <purpose> [--netrc]. Writes `token=` to $GITHUB_OUTPUT.
# APP_TOKEN_PLATFORM=<dir> uses a local platform checkout (platform development, tests).
set -euo pipefail
purpose=${1:?usage: app-token.sh <purpose> [--netrc]}
shift
ref=$( { sed -n 's/^ref: *//p' .platform-version 2>/dev/null || true; } | head -1)  # no stamp (adopted repo): main
ref=${ref:-main}
dir="${XDG_CACHE_HOME:-$HOME/.cache}/sdlc-foundry-spec-check/$ref"
fetch() {
  rm -rf "$dir" && mkdir -p "$dir"
  git -C "$dir" init -q && git -C "$dir" remote add origin https://github.com/ika100/sdlc-foundry.git
  git -C "$dir" fetch -q --depth 1 origin "$1" && git -C "$dir" checkout -q FETCH_HEAD
}
# a release tag never changes, so its checkout is reused; a branch (main) is fetched every time
if [ -n "${APP_TOKEN_PLATFORM:-}" ]; then
  dir=$APP_TOKEN_PLATFORM
else
  case "$ref" in v[0-9]*) [ -f "$dir/scripts/cplat/cplat.py" ] || fetch "$ref" ;; *) fetch "$ref" ;; esac
fi
if [ ! -f "$dir/scripts/cplat/ghapp.py" ]; then
  echo "::error::GitHub App cannot mint a token for ${GITHUB_REPOSITORY:-this repo}: platform $ref has no GitHub App support; run /platform:update"
  exit 1
fi
exec uv run --quiet "$dir/scripts/cplat/cplat.py" platform app token --purpose "$purpose" --repo-dir . --github-output token "$@"
