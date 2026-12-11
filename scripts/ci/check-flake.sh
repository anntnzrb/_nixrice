#!/usr/bin/env sh
# shellcheck disable=SC2312

set -eu

NIX_FLAKE_CHECKER_CHECK_OUTDATED=false \
    nix run --option eval-cache false --no-write-lock-file --inputs-from path:. nixpkgs#flake-checker -- \
    --check-owner --check-supported --fail-mode --no-telemetry \
    --nixpkgs-keys nixpkgs,nixpkgs-unstable

sh tests/ci/probes.sh

"$(dirname "$0")/snapshot.sh" . darwin home >/dev/null

check() {
    nix flake check --option eval-cache false --no-write-lock-file \
        --option allow-import-from-derivation false \
        --print-build-logs "$@" path:.
}

if test "$(uname -s)" = Linux; then
    check --all-systems --no-build
fi
check

# The Python gate only exists for Linux; a Mac builds it on a Linux builder.
if test "$(uname -s)" = Darwin; then
    nix build --no-link --option eval-cache false --no-write-lock-file \
        --print-build-logs path:.#checks.x86_64-linux.python
fi

nix develop --option eval-cache false --no-write-lock-file path:. \
    -c clan vars check --flake path:.
