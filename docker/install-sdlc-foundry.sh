#!/usr/bin/env bash
# Install the sdlc-foundry plugins and cplat of exactly the release tag in <version-file>, headless, into the plugin
# home of the runtime user (HOME=/app by default). Fails on any other version. Needs git and the claude CLI on PATH.
set -euo pipefail

version_file="${1:?usage: install-sdlc-foundry.sh <version-file>}"
version="$(tr -d '[:space:]' < "$version_file")"
if ! [[ "$version" =~ ^v?[0-9]+\.[0-9]+\.[0-9]+[A-Za-z0-9.+-]*$ ]]; then
  echo "install-sdlc-foundry: '$version' in $version_file is not a release tag" >&2
  exit 1
fi

export HOME="${SDLC_FOUNDRY_HOME:-/app}"
checkout="$HOME/sdlc-foundry"
plugins=(shared component svc api instance issue platform)

rm -rf "$checkout"
git clone --quiet --depth 1 --branch "$version" https://github.com/ika100/sdlc-foundry.git "$checkout"

# the checkout must be exactly the requested tag, nothing else
tag="$(git -C "$checkout" describe --tags --exact-match HEAD)"
if [ "$tag" != "$version" ]; then
  echo "install-sdlc-foundry: checked out '$tag', wanted '$version'" >&2
  exit 1
fi

claude plugin marketplace add "$checkout"
for plugin in "${plugins[@]}"; do
  claude plugin install "$plugin@sdlc-foundry"
done

# cplat is the launcher of the shared plugin; it resolves the platform scripts of the installed marketplace
launcher="$(find "$HOME/.claude/plugins/cache/sdlc-foundry/shared" -path '*/bin/cplat' | sort | tail -n 1)"
if [ -z "$launcher" ]; then
  echo "install-sdlc-foundry: the shared plugin did not install cplat" >&2
  exit 1
fi
ln -sf "$launcher" /usr/local/bin/cplat
# run it from the pinned checkout, never a fetched main (the launcher would clone main without CPLAT_PLATFORM)
CPLAT_PLATFORM="$checkout" cplat --help > /dev/null

installed="$(claude plugin list 2>&1 || true)"
for plugin in "${plugins[@]}"; do
  if ! grep -q "$plugin@sdlc-foundry" <<< "$installed"; then
    echo "install-sdlc-foundry: plugin $plugin is not installed" >&2
    exit 1
  fi
done
echo "install-sdlc-foundry: installed $version"
