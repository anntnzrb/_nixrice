#!/usr/bin/env python3
"""Remove stale stremio cache entries while stremio is not running."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

MAX_AGE_MINUTES = 10080


def main(argv: list[str] | None = None) -> int:
    """Delete top-level cache entries older than the retention window.

    Returns:
        The process exit status.
    """
    _ = argv
    pgrep = os.environ["PGREP"]
    cache = Path.home() / os.environ["CACHE_SUBDIR"]
    running = subprocess.run(  # noqa: S603 - fixed argv
        [pgrep, "-i", "stremio"],
        capture_output=True,
        check=False,
    )
    if running.returncode == 0:
        return 0
    if not cache.is_dir():
        return 0
    cutoff = time.time() - MAX_AGE_MINUTES * 60
    for entry in cache.iterdir():
        if entry.lstat().st_mtime < cutoff:
            if entry.is_dir() and not entry.is_symlink():
                shutil.rmtree(entry)
            else:
                entry.unlink()
    return 0


if __name__ == "__main__":
    sys.exit(main())
