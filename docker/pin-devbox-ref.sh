#!/bin/sh
# Answer Nix's question "which commit is devbox's release tag?" from pinned values.
#
# devbox's generated flake uses github:jetify-com/devbox/<version>. Nix resolves that tag through GitHub's
# anonymous API, whose hourly limit per IP is often used up on shared CI runners. This writes the answer
# into Nix's fetch cache in the form Nix stores it (domain "file", Nix 2.28), so nothing asks the API.
# Usage: pin-devbox-ref.sh <devbox version> <commit sha> <tree sha>
set -eu
version=$1 commit=$2 tree=$3
url="https://api.github.com/repos/jetify-com/devbox/commits/$version"
db="$HOME/.cache/nix/fetcher-cache-v3.sqlite"

dir=$(mktemp -d)
printf '{"sha":"%s","commit":{"tree":{"sha":"%s"}}}' "$commit" "$tree" > "$dir/source"
path=$(nix-store --add-fixed sha256 "$dir/source")
rm -r "$dir"

mkdir -p "$(dirname "$db")"
sqlite3 "$db" <<SQL
create table if not exists Cache (
    domain    text not null,
    key       text not null,
    value     text not null,
    timestamp integer not null,
    primary key (domain, key)
);
insert or replace into Cache values (
    'file',
    '{"name":"source","store":"/nix/store","url":"$url"}',
    '{"etag":"","storePath":"${path##*/}","url":"$url"}',
    $(date +%s)
);
SQL
