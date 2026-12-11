#!/usr/bin/env sh

set -eu

flake="path:$(cd "${1:-.}" && pwd -P)"

if test "$#" -gt 0; then
    shift
fi

if test "$#" -eq 0; then
    set -- nixos darwin home
fi

kinds="$(printf '%s\n' "$@" | jq -R . | jq -cs .)"

here="$(cd "$(dirname "$0")" && pwd)"
# eval-cache must stay off: path: flakes hash only the file list, not file
# contents, so working-tree edits would not invalidate cached evals.
targets="$(nix eval --impure --json --option eval-cache false --no-write-lock-file \
    --expr "import ${here}/targets.nix { all = true; flake = \"${flake}\"; }")"

printf '%s\n' "${targets}" | jq -r --argjson kinds "${kinds}" '
    def kind: .attr | split(".")[0] | sub("Configurations$"; "");
    sort_by(.attr) as $targets
    | [$kinds[] as $k | $targets[] | select(kind == $k)]
    | .[] | "\(kind).\(.name) \(.drvPath)"
'
