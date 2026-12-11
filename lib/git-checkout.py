#!/usr/bin/env python3
"""Clone or fast-forward an owned git checkout, never clobbering local work."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def git(directory: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """Run git in a checkout, capturing output however it exits.

    Returns:
        The completed process.
    """
    return subprocess.run(  # noqa: S603 - fixed argv prefix
        ["git", "-C", str(directory), *args],  # noqa: S607 - git from PATH
        capture_output=True,
        text=True,
        check=False,
    )


def fail(message: str) -> int:
    """Report a refusal and fail.

    Returns:
        The failure exit status.
    """
    print(message, file=sys.stderr)
    return 1


def clone_missing(
    repository: str, destination: Path, branch: str, env: dict[str, str]
) -> int | None:
    """Clone into a temporary sibling and move it into place atomically.

    Returns:
        None when the clone moved into place, else the failure exit status.
    """
    parent = destination.parent
    parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=".git-clone.", dir=parent))
    try:
        clone = subprocess.run(  # noqa: S603 - service-configured repository
            [  # noqa: S607 - git from PATH
                "git",
                "clone",
                "--branch",
                branch,
                "--single-branch",
                repository,
                str(temporary / "repository"),
            ],
            env=env,
            check=False,
        )
        if clone.returncode != 0:
            return clone.returncode
        if destination.exists() or destination.is_symlink():
            message = (
                "git-checkout: destination appeared during clone"
                "; refusing to replace it"
            )
            return fail(message)
        _ = shutil.move(str(temporary / "repository"), str(destination))
    finally:
        shutil.rmtree(temporary, ignore_errors=True)
    return None


def fast_forward(destination: Path, branch: str, env: dict[str, str]) -> int:
    """Fast-forward an unchanged checkout of the configured branch.

    Returns:
        The process exit status.
    """
    current = git(destination, "symbolic-ref", "--quiet", "--short", "HEAD")
    if current.returncode != 0:
        return 0
    if current.stdout.strip() != branch:
        print("git-checkout: working branch; skipping update")
        return 0
    changes = git(
        destination, "status", "--porcelain", "--untracked-files=normal"
    ).stdout
    if changes.strip():
        print("git-checkout: local changes; skipping update")
        return 0
    fetch = subprocess.run(  # noqa: S603 - fixed argv prefix
        ["git", "-C", str(destination), "fetch", "--no-tags", "origin", branch],  # noqa: S607 - git from PATH
        env=env,
        check=False,
    )
    if fetch.returncode != 0:
        return fetch.returncode
    return subprocess.run(  # noqa: S603 - fixed argv prefix
        ["git", "-C", str(destination), "merge", "--ff-only", "FETCH_HEAD"],  # noqa: S607 - git from PATH
        check=False,
    ).returncode


def main(argv: list[str] | None = None) -> int:
    """Clone or update the checkout described on the command line.

    Returns:
        The process exit status.
    """
    args = sys.argv[1:] if argv is None else argv
    repository, destination_arg, branch = args[0], args[1], args[2]
    update = args[3] if len(args) > 3 else ""  # noqa: PLR2004 - positional argv
    destination = Path(destination_arg)

    env = {
        **os.environ,
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_SSH_COMMAND": "ssh -o BatchMode=yes -o ConnectTimeout=15",
    }

    if not destination.exists() and not destination.is_symlink():
        failed = clone_missing(repository, destination, branch, env)
        if failed is not None:
            return failed
        if not update:
            return 0

    if destination.is_symlink() or not (destination / ".git").is_dir():
        return fail(
            f"git-checkout: destination is not an owned Git checkout: {destination}"
        )
    origin = git(destination, "remote", "get-url", "origin").stdout.strip()
    if origin != repository:
        return fail("git-checkout: unexpected origin; leaving checkout untouched")
    if update:
        os.execv(update, [update, str(destination)])  # noqa: S606 - hand-off is the point
    return fast_forward(destination, branch, env)


if __name__ == "__main__":
    sys.exit(main())
