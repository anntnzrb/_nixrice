#!/usr/bin/env bash

: "${BREW:?}" "${DECLARED_CASKS:?}" "${DECLARED_FORMULAE:?}"

export LC_ALL=C
status=0

"${BREW}" update --quiet || status=1
"${BREW}" upgrade || status=1
"${BREW}" cleanup || status=1

installed=$(mktemp)
trap 'rm -f "${installed}"' EXIT

report() {
    kind=$1
    declared=$2
    shift 2
    if ! "$@" >"${installed}"; then
        status=1
        return
    fi
    sort -u -o "${installed}" "${installed}"
    untracked=$(comm -23 "${installed}" "${declared}")
    if [[ -z "${untracked}" ]]; then
        return
    fi
    echo "brew: ${kind} installed outside rice:"
    for name in ${untracked}; do
        echo "  ${name}"
    done
}

report casks "${DECLARED_CASKS}" "${BREW}" list --cask -1
report formulae "${DECLARED_FORMULAE}" "${BREW}" leaves --installed-on-request

exit "${status}"
