"""Prune missing local app registrations and report stale system privacy paths."""

import os
import re
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from typing import cast

import liberion


def missing(path: Path) -> bool:
    """Distinguish missing paths from unreadable ones.

    Returns:
        True only for absent paths without symlink indirection.
    """
    try:
        _ = path.lstat()
    except FileNotFoundError:
        return path.resolve() == path
    except OSError:
        return False
    return False


def prune() -> None:
    """Unregister only missing bundles under local installation and cache roots."""
    tool = os.environ["LSREGISTER"]
    home = Path.home()
    roots = (Path("/Applications"), home / "Applications", home / "Library/Caches")
    dump = subprocess.run(  # noqa: S603 - fixed macOS tool
        [tool, "-dump"], capture_output=True, check=True, text=True, timeout=30
    )
    paths = {
        Path(match[1])
        for line in dump.stdout.splitlines()
        if (match := re.fullmatch(r"path: +(/.+\.app) \(0x[\da-fA-F]+\)", line))
    }
    stale = sorted(
        path
        for path in paths
        if any(root in path.parents for root in roots) and missing(path)
    )
    if stale:
        _ = subprocess.run(  # noqa: S603 - absolute paths passed as separate arguments
            [tool, "-u", *stale], check=True, timeout=30
        )
        print(f"app-registry: unregistered {len(stale)} missing apps")


def audit() -> None:
    """Report path decisions only. Bundle IDs and live denials are intentional."""
    database = Path(os.environ["TCC_DATABASE"])
    with closing(
        sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=0)
    ) as db:
        rows = cast(
            "list[tuple[str, str]]",
            db.execute(
                "SELECT service, client FROM access WHERE client_type = 1"
            ).fetchall(),
        )
    for service, client in rows:
        path = Path(client)
        if path.is_absolute() and missing(path):
            print(
                f"app-registry: review {service!r} in Privacy & Security,",
                f"missing executable {client!r}",
                file=sys.stderr,
            )


def main() -> None:
    """Keep activation and the independent audit running on macOS errors."""
    pending = Path(os.environ["AUDIT_PENDING"])
    retry = sys.argv[1:] == ["--audit-only"]
    if not retry:
        try:
            prune()
        except (OSError, subprocess.SubprocessError, UnicodeError) as error:
            print(
                f"app-registry: Launch Services unavailable: {error}", file=sys.stderr
            )
    # Even a denied database open registers the launchd executable in TCC.
    if sys.argv[1:] == ["--defer-audit"]:
        liberion.write_atomic(pending, "")
        return
    try:
        audit()
    except sqlite3.Error as error:
        if not retry or error.sqlite_errorcode != sqlite3.SQLITE_CANTOPEN:
            print(f"app-registry: privacy audit unavailable: {error}", file=sys.stderr)
    else:
        pending.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
