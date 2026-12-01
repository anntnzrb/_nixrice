"""Apply declared settings to a mutable JSON configuration file.

Some applications own their configuration files and rewrite them with atomic
renames, so the files cannot be store symlinks. This deep-merges the declared
settings into the live file: keys the declaration does not set, including ones
written by the application, survive. When the file changes, an optional reload
command runs so a running process adopts the file instead of overwriting it
from memory on its next write. The functions are importable for callers whose
apply flow needs more than the command line offers.
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import cast

type Json = str | int | float | bool | list[Json] | dict[str, Json] | None
type JsonObject = dict[str, Json]


class Args(argparse.Namespace):
    """Parsed command line."""

    declared: Path = Path()
    target: Path = Path()
    into_key: str | None = None
    reload: str | None = None


def say(message: str) -> None:
    """Print a message prefixed with the tool name."""
    _ = sys.stdout.write(f"merge-settings: {message}\n")
    _ = sys.stdout.flush()


def parse_json(raw: str | bytes) -> Json:
    """Decode JSON text; the result is untrusted until narrowed by the caller.

    Returns:
        The decoded value.
    """
    return cast("Json", json.loads(raw))


def load_object(path: Path) -> JsonObject | None:
    """Read a JSON object.

    Returns:
        The object, or None when the file is missing or not an object.
    """
    try:
        data = parse_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def write_object(path: Path, data: JsonObject) -> None:
    """Replace a JSON file atomically."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2)
        _ = handle.write("\n")
    _ = Path(tmp).replace(path)


def merge(base: JsonObject, overlay: JsonObject) -> None:
    """Deep-merge overlay into base; overlay leaves win."""
    for key, value in overlay.items():
        current = base.get(key)
        if isinstance(value, dict) and isinstance(current, dict):
            merge(current, value)
        else:
            base[key] = value


def apply(declared_path: Path, target: Path, into_key: str | None = None) -> bool:
    """Merge the declared settings into the target file.

    With `into_key`, the merge happens inside the target's value at that key
    when the key is present, and at the top level when it is absent.

    Returns:
        True if the file changed.

    Raises:
        SystemExit: The declaration or the merge target is not a JSON object.
    """
    declared = load_object(declared_path)
    if declared is None:
        msg = f"{declared_path} is not a JSON object"
        raise SystemExit(msg)
    live = load_object(target) if target.exists() else {}
    if live is None:
        msg = f"{target} is not a JSON object"
        raise SystemExit(msg)
    before = json.dumps(live, sort_keys=True)
    settings = live
    if into_key is not None and into_key in live:
        stored = live[into_key]
        if not isinstance(stored, dict):
            msg = f"{target}: {into_key} is not a JSON object"
            raise SystemExit(msg)
        settings = stored
    merge(settings, declared)
    if json.dumps(live, sort_keys=True) == before:
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    write_object(target, live)
    say(f"applied settings to {target}")
    return True


def reload_service(command: str) -> None:
    """Run the reload command, best effort."""
    argv = shlex.split(command)
    if not argv or not os.access(argv[0], os.X_OK):
        return
    result = subprocess.call(  # noqa: S603 - argv built from fixed paths
        argv, stdin=subprocess.DEVNULL
    )
    if result != 0:
        say("reload failed; the next restart applies the settings")


def main(argv: list[str] | None = None) -> int:
    """Run the command line.

    Returns:
        The exit status.
    """
    parser = argparse.ArgumentParser(prog="merge-settings")
    _ = parser.add_argument("--declared", required=True, type=Path)
    _ = parser.add_argument("--target", required=True, type=Path)
    _ = parser.add_argument("--into-key")
    _ = parser.add_argument("--reload")
    args = parser.parse_args(argv, namespace=Args())
    if apply(args.declared, args.target, args.into_key) and args.reload is not None:
        reload_service(args.reload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
