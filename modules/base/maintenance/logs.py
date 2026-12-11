"""Trim oversized log files in place so O_APPEND writers keep working."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

DEFAULT_MAX_BYTES = 5 * 1024 * 1024
DEFAULT_KEEP_BYTES = 1024 * 1024


class Args(argparse.Namespace):
    """Parsed command line."""

    directory: Path = Path()
    max_bytes: int = DEFAULT_MAX_BYTES
    keep_bytes: int = DEFAULT_KEEP_BYTES


def say(message: str) -> None:
    """Report one line to the service log."""
    print(f"logs: {message}", flush=True)


def trim_file(path: Path, keep_bytes: int) -> tuple[int, int]:
    """Keep the tail of ``path`` in place, starting at a line boundary.

    The same inode is rewritten ``r+`` and truncated so a launchd writer
    holding an O_APPEND descriptor keeps appending after the kept tail.

    Returns:
        The old and new sizes in bytes.
    """
    with path.open("r+b") as handle:
        old = handle.seek(0, 2)
        _ = handle.seek(max(0, old - keep_bytes))
        tail = handle.read(keep_bytes)
        newline = tail.find(b"\n")
        kept = tail[newline + 1 :] if newline >= 0 else b""
        _ = handle.seek(0)
        _ = handle.write(kept)
        _ = handle.truncate()
    return old, len(kept)


def trim_logs(directory: Path, *, max_bytes: int, keep_bytes: int) -> None:
    """Trim every oversized ``*.log`` file directly in ``directory``."""
    try:
        entries = sorted(directory.iterdir())
    except OSError as error:
        say(f"{directory}: cannot list: {error.strerror or error}")
        return
    for entry in entries:
        if entry.suffix != ".log" or entry.is_symlink() or not entry.is_file():
            continue
        try:
            if entry.stat().st_size <= max_bytes:
                continue
            old, new = trim_file(entry, keep_bytes)
        except OSError as error:
            say(f"{entry.name}: cannot trim: {error.strerror or error}")
            continue
        say(f"trimmed {entry.name} {old} -> {new}")


def main() -> int:
    """Run the command line.

    Returns:
        The process exit status.
    """
    parser = argparse.ArgumentParser(description="Trim oversized logs in place.")
    _ = parser.add_argument("directory", type=Path)
    _ = parser.add_argument("--max-bytes", type=int, default=DEFAULT_MAX_BYTES)
    _ = parser.add_argument("--keep-bytes", type=int, default=DEFAULT_KEEP_BYTES)
    args = parser.parse_args(namespace=Args())
    trim_logs(args.directory, max_bytes=args.max_bytes, keep_bytes=args.keep_bytes)
    return 0


if __name__ == "__main__":
    sys.exit(main())
