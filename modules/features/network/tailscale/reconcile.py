#!/usr/bin/env python3
"""Reconcile tailscale listener ownership against the current manifest."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import liberion


def remove_listener(entry: liberion.JsonObject) -> bool:
    """Run the entry's stop argv, reporting both the attempt and a failure.

    Returns:
        Whether the listener was removed.

    Raises:
        TypeError: The entry's stop is not a list.
    """
    port = entry["port"]
    stop = entry["stop"]
    if not isinstance(stop, list):
        msg = f"stop must be a list: {entry!r}"
        raise TypeError(msg)
    argv = [str(arg) for arg in stop]
    print(f"tailscale: removing owned listener {port}", file=sys.stderr)
    if subprocess.run(argv, check=False).returncode != 0:  # noqa: S603 - recorded argv
        print(
            "tailscale: keeping listener ownership to retry on the next switch",
            file=sys.stderr,
        )
        return False
    return True


def main(argv: list[str] | None = None) -> int:
    """Reconcile the owned-listener state file with the activation manifest.

    Returns:
        The process exit status.

    Raises:
        TypeError: The manifest is not a JSON list.
    """
    args = sys.argv[1:] if argv is None else argv
    state = Path(args[0])
    raw = liberion.parse_json(Path(args[1]).read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        msg = f"{args[1]}: manifest must be a JSON list"
        raise TypeError(msg)
    manifest: list[liberion.JsonObject] = [
        entry for entry in raw if isinstance(entry, dict)
    ]
    liberion.reconcile_owned(state, manifest, key="port", remove=remove_listener)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
