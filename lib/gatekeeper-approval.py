"""Approve apps for Gatekeeper: staple, assess, then mark quarantine approved.

Homebrew inherits WebKit's QTN_FLAG_USER_APPROVED (0x40) when the user has
already approved an app once. This activation script grants the same approval
to freshly placed apps: it staples notarization tickets, asks Gatekeeper to
assess the app, and only then records the approval bit in the quarantine
xattr. Every failure is a warning; activation never fails because of it.
"""

from __future__ import annotations

import os
import string
import subprocess
import sys
from pathlib import Path

USER_APPROVED = 0x40

HEX_DIGITS = frozenset(string.hexdigits)


def run(*argv: str) -> subprocess.CompletedProcess[str]:
    """Run a command quietly.

    Returns:
        The completed process; a nonzero exit status is not an error.
    """
    return subprocess.run(  # noqa: S603 - fixed argv
        list(argv), capture_output=True, text=True, check=False
    )


def warn(message: str) -> None:
    """Print one prefixed line to stderr."""
    _ = sys.stderr.write(f"gatekeeper-approval: {message}\n")


def staple(target: Path) -> None:
    """Staple the notarization ticket, unless one is already stapled."""
    if run("xcrun", "stapler", "validate", "-q", str(target)).returncode == 0:
        return
    if run("xcrun", "stapler", "staple", "-q", str(target)).returncode != 0:
        warn(
            f"could not staple {target}; Gatekeeper may need the network for assessment"
        )


def staple_app(app: Path) -> None:
    """Staple helper .app bundles deepest first, then the app itself."""
    contents = app / "Contents"
    if contents.is_dir():
        helpers = [
            path
            for root, dirs, _files in os.walk(contents, topdown=False)
            for name in dirs
            if name.endswith(".app")
            for path in [Path(root) / name]
        ]
        for helper in helpers:
            staple(helper)
    staple(app)


def approve_app(app: Path) -> None:
    """Staple, assess, and record user approval for one app."""
    if not app.is_dir():
        return

    read = run("xattr", "-p", "com.apple.quarantine", str(app))
    if read.returncode != 0:
        return

    quarantine = read.stdout.strip("\n")
    flags, _separator, _rest = quarantine.partition(";")
    if not flags or any(char not in HEX_DIGITS for char in flags):
        warn(f"{app} has malformed quarantine flags; leaving them unchanged")
        return

    if int(flags, 16) & USER_APPROVED:
        return

    staple_app(app)

    if run("spctl", "--assess", "--type", "execute", str(app)).returncode != 0:
        warn(f"{app} failed Gatekeeper assessment; leaving quarantine unapproved")
        return

    rest = quarantine[len(flags) :]
    approved_flags = format(int(flags, 16) | USER_APPROVED, f"0{len(flags)}x")
    write = run(
        "xattr", "-rsw", "com.apple.quarantine", f"{approved_flags}{rest}", str(app)
    )
    if write.returncode != 0:
        warn(f"could not record approval for {app}; will retry on the next switch")


def main(argv: list[str] | None = None) -> int:
    """Approve every app named on the command line.

    Returns:
        Always 0: Gatekeeper failures must not abort activation.
    """
    args = sys.argv[1:] if argv is None else argv
    for name in args:
        approve_app(Path(name))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
