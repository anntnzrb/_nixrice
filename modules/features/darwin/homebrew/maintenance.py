#!/usr/bin/env python3
"""Update Homebrew and report packages installed outside the declared set."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


def run(argv: list[str]) -> subprocess.CompletedProcess[str]:
    """Run a command, capturing its output however it exits.

    Returns:
        The completed process.
    """
    result = subprocess.run(  # noqa: S603 - fixed argv
        argv,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode:
        print(f"brew: {argv[1]} failed (exit {result.returncode})", file=sys.stderr)
        print(result.stderr or result.stdout, file=sys.stderr, end="")
    return result


def report(kind: str, declared: str, argv: list[str]) -> bool:
    """Print installed entries missing from the declared file, one per line.

    Returns:
        Whether listing succeeded.
    """
    result = run(argv)
    if result.returncode != 0:
        return False
    names = sorted(set(result.stdout.split()) - set(declared.split()))
    if not names:
        return True
    print(f"brew: {kind} installed outside rice:")
    for name in names:
        print(f"  {name}")
    return True


def main(argv: list[str] | None = None) -> int:
    """Update, upgrade and clean up; report undeclared casks and formulae.

    Returns:
        1 when any step failed, else 0.
    """
    _ = argv
    brew = os.environ["BREW"]
    status = 0
    for step in (["update", "--quiet"], ["upgrade"], ["cleanup"]):
        if run([brew, *step]).returncode != 0:
            status = 1
    for kind, variable, listing in (
        ("casks", "DECLARED_CASKS", [brew, "list", "--cask", "-1"]),
        ("formulae", "DECLARED_FORMULAE", [brew, "leaves", "--installed-on-request"]),
    ):
        declared = Path(os.environ[variable]).read_text(encoding="utf-8")
        if not report(kind, declared, listing):
            status = 1
    return status


if __name__ == "__main__":
    sys.exit(main())
