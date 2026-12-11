"""Name the derivations whose own content changed between two sets of targets.

``just report`` compares configuration values with store hashes masked, so a
rebuilt script inside a package looks unchanged there. This compares every
derivation in both closures with the hashes of other store paths masked and the
files it names hashed by content: a derivation that differs only because an
input moved compares equal, and one whose text or sources changed does not.
"""

from __future__ import annotations

import ast
import functools
import hashlib
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path
from typing import cast

STORE = os.environ.get("NIX_STORE_DIR", "/nix/store")
# A store path, split into its root (hash and name) and the file below it.
REFERENCE = re.compile(
    rf"({re.escape(STORE)}/)[a-z0-9]{{32}}-([A-Za-z0-9+._?=-]+)(/[A-Za-z0-9+._?=@/-]*)?"
)
LIMIT = 40

type Output = tuple[str, str, str, str]
type Derivation = tuple[
    list[Output],
    list[tuple[str, list[str]]],
    list[str],
    str,
    str,
    list[str],
    list[tuple[str, str]],
]


def digest(data: bytes) -> str:
    """Hash bytes.

    Returns:
        The hex SHA-256 digest.
    """
    return hashlib.sha256(data).hexdigest()


@functools.cache
def content(path: Path) -> str:
    """Hash a file or tree with the store hashes inside it masked.

    Returns:
        A digest of what the path holds.
    """
    if path.is_symlink():
        return mask(str(path.readlink()), frozenset())
    if path.is_dir():
        children = sorted(path.iterdir())
        return digest(repr([(c.name, content(c)) for c in children]).encode())
    if not path.is_file():
        return "missing"
    text = path.read_bytes().decode(errors="surrogateescape")
    return digest(mask(text, frozenset()).encode(errors="surrogateescape"))


def mask(text: str, sources: frozenset[str]) -> str:
    """Hide store hashes, replacing references into ``sources`` by their content.

    Returns:
        The text with only what a change of its own could alter.
    """

    def replace(found: re.Match[str]) -> str:
        store, name, below = found.group(1), found.group(2), found.group(3) or ""
        root = found.group(0).removesuffix(below)
        # A whole flake source tree changes with every commit; only the files
        # named inside it matter.
        if root in sources and (below or name != "source"):
            return f"<{content(Path(root + below))}>"
        return f"{store}HASH-{name}{below}"

    return REFERENCE.sub(replace, text)


@functools.cache
def read(path: str) -> tuple[str, tuple[str, ...]]:
    """Fingerprint one derivation without its inputs.

    Returns:
        The digest of its own content and the derivations it depends on.
    """
    # A .drv file is `Derive(...)` around Python-compatible literals.
    text = Path(path).read_text(encoding="utf-8", errors="surrogateescape")
    parsed = cast("Derivation", ast.literal_eval(text.removeprefix("Derive")))
    outputs, inputs, sources, system, builder, args, env = parsed
    fixed = [(algorithm, expected) for _, _, algorithm, expected in outputs if expected]
    if fixed:
        own: object = fixed
    else:
        named = frozenset(sources)
        own = (
            system,
            mask(builder, named),
            [mask(arg, named) for arg in args],
            sorted((key, mask(value, named)) for key, value in env),
        )
    return digest(repr(own).encode(errors="surrogateescape")), tuple(
        drv for drv, _ in inputs
    )


def closure(root: str) -> Counter[tuple[str, str]]:
    """Collect the name and fingerprint of every derivation below ``root``.

    Returns:
        How often each pair occurs in the closure.
    """
    seen: set[str] = set()
    pending = [root]
    found: Counter[tuple[str, str]] = Counter()
    while pending:
        path = pending.pop()
        if path in seen:
            continue
        seen.add(path)
        own, inputs = read(path)
        name = Path(path).name.split("-", 1)[1].removesuffix(".drv")
        found[name, own] += 1
        pending += inputs
    return found


def targets(path: str) -> dict[str, tuple[str, str]]:
    """Read the machines and homes from ``scripts/ci/targets.nix`` output.

    Returns:
        Name and derivation path by flake attribute, without dev shells.
    """
    listed = cast(
        "list[dict[str, str]]", json.loads(Path(path).read_text(encoding="utf-8"))
    )
    return {
        t["attr"]: (t["name"], t["drvPath"])
        for t in listed
        if not t["attr"].startswith("devShells.")
    }


def main(argv: list[str]) -> int:
    """Print a markdown section per target whose derivations changed.

    Returns:
        The process exit status.
    """
    before, after = targets(argv[0]), targets(argv[1])
    for attr in sorted(before.keys() & after.keys()):
        name, new = after[attr]
        old = closure(before[attr][1])
        current = closure(new)
        changed = sorted({n for n, _ in (old - current) + (current - old)})
        if not changed:
            continue
        print(f"\n### {name}: changed derivations\n")
        for derivation in changed[:LIMIT]:
            print(f"- `~ {derivation}`")
        if len(changed) > LIMIT:
            print(f"- ... and {len(changed) - LIMIT} more")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
