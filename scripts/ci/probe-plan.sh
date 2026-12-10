#!/usr/bin/env sh

set -eu

here="$(cd "$(dirname "$0")" && pwd)"
parts="$(nix eval --impure --raw --expr "toString (import ${here}/parts.nix)")"

jq -nc --argjson parts "${parts}" '
    ["nixos-probe", "darwin-probe"]
    + [range($parts) | "home-probe/\(.)"]
    + [range($parts) | "home-darwin-probe/\(.)"]
    | map({target: .})
'
