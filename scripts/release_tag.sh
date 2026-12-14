#!/usr/bin/env bash
# Read or create a non-moving version ref. Never force-push.
set -euo pipefail
mode="$1"
tag="$2"
commit="$3"
[[ "$tag" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]]
[[ "$commit" =~ ^[0-9a-f]{40}$ ]]
[[ "$mode" == check || "$mode" == ensure ]]
ref="refs/tags/$tag"

remote_commit() {
  local rows
  rows="$(git ls-remote origin "$ref" "$ref^{}")" || return 1
  printf '%s\n' "$rows" | awk -v plain="$ref" -v peeled="$ref^{}" '
    $2 == plain { direct=$1 }
    $2 == peeled { resolved=$1 }
    END { if (resolved != "") print resolved; else if (direct != "") print direct }
  '
}

existing="$(remote_commit)"
if [[ -n "$existing" && "$existing" != "$commit" ]]; then
  echo "Version Git tag points to another commit; refusing publication."
  exit 1
fi
if [[ "$mode" == ensure && -z "$existing" ]]; then
  git push origin "$commit:$ref"
  [[ "$(remote_commit)" == "$commit" ]]
fi
