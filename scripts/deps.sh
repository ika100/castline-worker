#!/usr/bin/env bash
# Platform-owned (spec 095): the recipes behind `devbox run audit`, `devbox run deps-findings` and `devbox run deps-bump`.
#   deps.sh audit                    pip-audit what uv.lock pins (#936: not the environment it runs in)
#   deps.sh findings <out-file>      write pip-audit's JSON report on uv.lock to <out-file>
#   deps.sh bump <package> <version> move <package> to <version> in uv.lock (and pyproject.toml when needed)
# Only pyproject.toml and uv.lock ever change.
set -euo pipefail

[ "${1:-}" = "--" ] && shift
cmd="${1:-}"
[ $# -gt 0 ] && shift
[ "${1:-}" = "--" ] && shift
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
helper="$here/deps_pyproject.py"

# The pip-audit version devbox.json pins (the pin scripts/bump_template_pins.py moves); empty: the latest
pip_audit_version() {
  sed -n 's/.*"pip-audit@\([0-9][0-9.]*\)".*/\1/p' "$here/../devbox.json" 2>/dev/null | head -n 1
}

# pip-audit on an export of uv.lock, so the result depends on the repo, not on the Python that runs it (#936).
# Every workspace member's dependencies, never the members themselves (#1244: without --all-packages a workspace
# exports only the root's). pip-audit runs from uvx in its own environment: devbox's Nix pip-audit has no pip, and
# its pip_api calls `python -m pip` at import even with --disable-pip (#1244).
#
# export_lock <recipe> <req-file>: uv.lock must exist and match pyproject.toml (--locked, not --frozen, which
# exports a stale lock without complaint); otherwise the last stderr line names the file (spec 229).
export_lock() {
  local recipe="$1" req="$2"
  if [ ! -f uv.lock ]; then
    echo "$recipe: uv.lock: read failed (missing)" >&2
    return 1
  fi
  if ! uv export --locked --no-hashes --no-emit-workspace --all-packages --all-extras > "$req"; then
    echo "$recipe: uv.lock: uv export --locked failed (out of date with pyproject.toml, or unreadable)" >&2
    return 1
  fi
}

pip_audit() { # <req-file> [pip-audit args]
  local req="$1" ver
  shift
  ver="$(pip_audit_version)"
  uvx --from "pip-audit${ver:+==$ver}" pip-audit -r "$req" --no-deps --disable-pip "$@"
}

locked_audit() { # <recipe> [pip-audit args]
  local recipe="$1" req rc=0
  shift
  req="$(mktemp)"
  if ! export_lock "$recipe" "$req"; then
    rm -f "$req"
    return 1
  fi
  pip_audit "$req" "$@" || rc=$?
  rm -f "$req"
  return "$rc"
}

findings() {
  local out="${1:-}"
  if [ -z "$out" ]; then
    echo "usage: devbox run deps-findings <out-file>" >&2
    exit 2
  fi
  rm -f "$out"
  # an unreadable or stale lock stops here; only pip-audit's exit 1 (vulnerabilities found, report written) is tolerated
  local req
  req="$(mktemp)"
  if ! export_lock deps-findings "$req"; then
    rm -f "$req"
    exit 1
  fi
  pip_audit "$req" -f json -o "$out" >&2 || true
  rm -f "$req"
  if [ ! -s "$out" ] || ! python3 -c 'import json, sys; json.load(open(sys.argv[1]))' "$out" 2>/dev/null; then
    echo "deps-findings: pip-audit wrote no valid JSON report" >&2
    exit 1
  fi
}

lock_ok() { # every locked copy of $1 is $2 or higher
  python3 "$helper" satisfied "$1" "$2"
}

bump() {
  if [ $# -ne 2 ]; then
    echo "usage: devbox run deps-bump <package> <version>" >&2
    exit 2
  fi
  local pkg="$1" ver="$2" norm
  norm="$(python3 "$helper" normalize "$pkg")"
  if [ -z "$(python3 "$helper" locked "$norm")" ]; then
    echo "deps-bump: $pkg is not a dependency of this repo" >&2
    exit 2
  fi
  # the first lock may fail when a declared specifier excludes the version: the direct path below handles that
  uv lock --upgrade-package "$norm==$ver" >&2 || true
  if ! lock_ok "$norm" "$ver"; then
    if flags="$(python3 "$helper" section "$norm")"; then
      # direct dependency: raise the lower bound where it is declared
      # shellcheck disable=SC2086
      uv add --no-sync $flags "$norm>=$ver" >&2 || { echo "deps-bump: uv add failed for $pkg" >&2; exit 1; }
    else
      # transitive dependency: one constraint in [tool.uv] constraint-dependencies
      python3 "$helper" constrain "$norm" "$ver" || { echo "deps-bump: cannot constrain $pkg" >&2; exit 1; }
      uv lock >&2 || { echo "deps-bump: uv lock failed for $pkg" >&2; exit 1; }
    fi
  fi
  if ! lock_ok "$norm" "$ver"; then
    echo "deps-bump: uv.lock still resolves $pkg below $ver" >&2
    exit 1
  fi
}

# bandit scans the package's real location: ./src and <member>/src of a uv workspace (#1327). No such directory, or
# bandit missing from the dev dependencies, is a failure: a gate that scans nothing must not be green.
run_bandit() {
  local dirs=() d
  for d in src */src; do
    [ -d "$d" ] && dirs+=("$d")
  done
  if [ -z "${dirs[*]:-}" ]; then
    echo "bandit: no src/ directory (looked for src and <member>/src); nothing would be scanned" >&2
    return 1
  fi
  if ! uv run bandit --version >/dev/null 2>&1; then
    echo "bandit: not installed in this repo's environment; add it to the dev dependencies: uv add --dev bandit" >&2
    return 1
  fi
  uv run bandit -r "${dirs[@]}" -q
}

case "$cmd" in
  audit) locked_audit audit "$@" ;;
  findings) findings "$@" ;;
  bump) bump "$@" ;;
  bandit) run_bandit ;;
  *) echo "usage: deps.sh audit | findings <out-file> | bandit | bump <package> <version>" >&2; exit 2 ;;
esac
