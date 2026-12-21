#!/usr/bin/env bash
# Checks .trivyignore.yaml, the vulnerabilities this repo accepts after a review (platform spec 232). Both image scans of
# ci.yml read it: main's build and the release tag's release-image job. Each entry needs a CVE or GHSA id, a statement
# (the reason) and an unquoted expired_at date after today and at most 30 days ahead. An entry that breaks a rule fails
# the build, so an accepted finding is reviewed again instead of staying hidden. Same rules as
# `cplat component release accepted`. Platform-owned: /platform:update replaces this file; the list itself is yours.
#   scripts/accepted-cves.sh [file]       (ACCEPTED_CVES_TODAY=YYYY-MM-DD sets today, for tests)
set -euo pipefail
file="${1:-.trivyignore.yaml}"
if [ ! -f "$file" ]; then
  printf 'vulnerabilities: []\n' > "$file"
  echo "accepted-cves: no $file: wrote an empty one (no accepted vulnerabilities)"
  exit 0
fi
today="${ACCEPTED_CVES_TODAY:-$(date -u +%F)}"
limit="$(date -u -d "$today +30 days" +%F 2>/dev/null || date -u -j -v+30d -f %F "$today" +%F)"
awk -v today="$today" -v limit="$limit" -v file="$file" '
function trim(s) { sub(/^[ \t]+/, "", s); sub(/[ \t\r]+$/, "", s); return s }
function unquote(s,   c) { c = substr(s, 1, 1); if (length(s) > 1 && (c == "\"" || c == q) && substr(s, length(s)) == c) s = substr(s, 2, length(s) - 2); return s }
function bad(msg) { print "INVALID: " msg; failed = 1 }
function finish(   name) {
  if (!open) return
  open = 0
  name = (id != "" ? id : "entry " n)
  ok = 1
  if (id !~ /^CVE-[0-9][0-9][0-9][0-9]-[0-9][0-9][0-9][0-9]+$/ && id !~ /^GHSA-[0-9a-z][0-9a-z][0-9a-z][0-9a-z]-[0-9a-z][0-9a-z][0-9a-z][0-9a-z]-[0-9a-z][0-9a-z][0-9a-z][0-9a-z]$/) { bad(name ": id must be a CVE-YYYY-N or GHSA-xxxx-xxxx-xxxx id"); ok = 0 }
  if (statement == "" || statement == ">" || statement == "|") { bad(name ": no statement on its line: say why the finding is accepted"); ok = 0 }
  if (until !~ /^[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]$/) { bad(name ": expired_at must be an unquoted date YYYY-MM-DD at most 30 days ahead"); ok = 0 }
  else if (until <= today) { bad(name ": expired on " until ": fix the finding, or review it again and set a new expired_at at most 30 days ahead"); ok = 0 }
  else if (until > limit) { bad(name ": expired_at " until " is more than 30 days ahead (latest " limit ")"); ok = 0 }
  if (ok) { print "accepted: " id " (until " until ": " statement ")"; accepted++ }
}
BEGIN { q = sprintf("%c", 39); indent = -1 }
/^[ \t]*(#|$)/ { next }
/^[^ \t-]/ {
  finish()
  key = $0; sub(/:.*/, "", key)
  if (key != "vulnerabilities") bad(file ": `" key ":` is not supported; only `vulnerabilities:` entries are accepted")
  next
}
/^[ \t]*- / && (indent < 0 || match($0, /^[ \t]*/) && RLENGTH == indent) {
  match($0, /^[ \t]*/); indent = RLENGTH
  finish()
  open = 1; n++; id = ""; statement = ""; until = ""
  line = $0; sub(/^[ \t]*- /, "", line)
  if (line !~ /^id:/) bad(file ": entry " n " must start with `- id:`")
}
open {
  line = $0
  match(line, /^[ \t]*/)
  if (RLENGTH < indent) { bad(file ": line " NR " is not inside an entry: indent it like the `- id:` lines"); next }
  if (RLENGTH != indent && RLENGTH != indent + 2) next   # a nested value (a paths: list): not ours to check
  sub(/^[ \t]*(- )?/, "", line)
  k = line; sub(/:.*/, "", k)
  v = line; if (index(v, ":")) v = substr(v, index(v, ":") + 1); else v = ""
  v = trim(v)
  if (k == "id") id = unquote(v)
  else if (k == "statement") statement = unquote(v)
  else if (k == "expired_at") until = v
}
END {
  finish()
  if (!failed && !accepted) print "accepted-cves: " file " lists no accepted vulnerabilities"
  exit failed
}' "$file"
