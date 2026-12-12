"""Prune missing local app registrations and report stale system privacy paths."""

import os
import re
import subprocess
import sys
from pathlib import Path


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


def main() -> None:
    """Keep activation and the independent audit running on macOS errors."""
    try:
        prune()
    except (OSError, subprocess.SubprocessError, UnicodeError) as error:
        print(f"app-registry: Launch Services unavailable: {error}", file=sys.stderr)


if __name__ == "__main__":
    main()
