"""Shared helpers for the repository's Python scripts.

`lib.liberion.pythonScript` installs this file beside every script, so a
script imports it as `import liberion`; tests find it through pytest's
`pythonpath`. It holds only contracts that two or more scripts share.
"""

from __future__ import annotations

import fcntl
import json
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from collections.abc import Callable, Generator

type Json = str | int | float | bool | list[Json] | dict[str, Json] | None
type JsonObject = dict[str, Json]


def parse_json(raw: str | bytes) -> Json:
    """Decode JSON text; the result is untrusted until the caller narrows it.

    Returns:
        The decoded value.
    """
    return cast("Json", json.loads(raw))


def read_json_object(path: Path) -> JsonObject | None:
    """Read a JSON object from a file.

    Returns:
        The object, or None when the file is missing, unreadable or not an object.
    """
    try:
        data = parse_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def write_atomic(path: Path, text: str, *, mode: int | None = None) -> None:
    """Replace a file through a sibling temporary file and a rename.

    Readers never see a partial file. The parent directory is created first.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w", dir=path.parent, prefix=f".{path.name}.", encoding="utf-8", delete=False
    ) as handle:
        _ = handle.write(text)
        temporary = Path(handle.name)
    if mode is not None:
        temporary.chmod(mode)
    _ = temporary.replace(path)


def write_json(path: Path, data: Json, *, mode: int | None = None) -> None:
    """Replace a file with indented JSON and a trailing newline."""
    write_atomic(path, json.dumps(data, indent=2) + "\n", mode=mode)


@contextmanager
def file_lock(path: Path, *, wait: bool = True) -> Generator[bool]:
    """Hold an exclusive advisory lock on `path` for the block.

    Args:
        path: Lock file, created together with its parent directory.
        wait: Block until the lock is free; otherwise give up at once.

    Yields:
        Whether the lock is held. False only when `wait` is false and another
        process holds it.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    flags = fcntl.LOCK_EX if wait else fcntl.LOCK_EX | fcntl.LOCK_NB
    with path.open("a", encoding="utf-8") as handle:
        try:
            fcntl.flock(handle, flags)
        except BlockingIOError:
            yield False
            return
        yield True


def owned_key(entry: JsonObject, key: str) -> str | int:
    """Read the identity of an owned-state entry.

    Returns:
        The entry's identity value.

    Raises:
        TypeError: The entry has no string or integer at `key`.
    """
    value = entry.get(key)
    if isinstance(value, str | int) and not isinstance(value, bool):
        return value
    msg = f"owned entry needs a string or integer {key!r}: {entry!r}"
    raise TypeError(msg)


def reconcile_owned(
    state: Path,
    manifest: list[JsonObject],
    *,
    key: str,
    remove: Callable[[JsonObject], bool],
) -> None:
    """Undo what the previous configuration owned and this one no longer claims.

    Every entry recorded in `state` whose `key` is missing from `manifest` is
    passed to `remove`. An entry `remove` could not undo stays recorded so the
    next run retries it. The new record is the manifest plus those carried
    entries, one per key (manifest first), sorted by key, world readable.

    Raises:
        TypeError: The recorded state is not a JSON list.
    """
    claimed = {owned_key(entry, key) for entry in manifest}
    recorded = parse_json(state.read_text(encoding="utf-8")) if state.exists() else []
    if not isinstance(recorded, list):
        msg = f"{state}: owned state must be a JSON list"
        raise TypeError(msg)
    carried = [
        entry
        for entry in recorded
        if isinstance(entry, dict)
        and owned_key(entry, key) not in claimed
        and not remove(entry)
    ]
    unique: dict[str | int, JsonObject] = {}
    for entry in [*manifest, *carried]:
        _ = unique.setdefault(owned_key(entry, key), entry)
    ordered: list[Json] = [
        unique[identity]
        for identity in sorted(unique, key=lambda item: (isinstance(item, str), item))
    ]
    write_json(state, ordered, mode=0o644)
