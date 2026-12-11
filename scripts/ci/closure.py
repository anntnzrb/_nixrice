"""Closure and dependency facts for agents: one subcommand each, JSON on stdout.

Wraps ``nix path-info``, ``nix why-depends``, ``dix`` and ``flake.lock`` so a
question about size, presence or duplication is answered with data instead of
terminal output. Errors are one JSON object on stderr with exit status 1.

Targets are a store path, ``current`` (the running system) or a machine or home
name from ``targets.nix``; a configuration that is not built is an error, never
an implicit build.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections import defaultdict, deque
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, TypedDict, cast

if TYPE_CHECKING:
    from collections.abc import Iterable

HERE = Path(__file__).resolve().parent
CURRENT = "/run/current-system"
# Paths whose references are the package lists a module edits.
PACKAGE_SETS = ("system-path", "home-manager-path", "user-environment")
VERSION = re.compile(r"-(?=\d)")
HASH_LENGTH = 33

type Json = str | int | float | bool | list[Json] | dict[str, Json] | None


class ClosureError(Exception):
    """A failure the caller can act on; reported as JSON."""


class PathInfo(TypedDict):
    """One entry of ``nix path-info --json --json-format 2``."""

    narSize: int
    references: list[str]


class PathInfoDoc(TypedDict):
    """The ``nix path-info --json --json-format 2`` document."""

    info: dict[str, PathInfo]
    storeDir: str


class Target(TypedDict):
    """One entry of ``targets.nix``."""

    name: str
    attr: str
    out: str


class LockNode(TypedDict, total=False):
    """One node of ``flake.lock``."""

    inputs: dict[str, str | list[str]]
    locked: dict[str, str | int]


class Lock(TypedDict):
    """The ``flake.lock`` document."""

    nodes: dict[str, LockNode]
    root: str


@dataclass(frozen=True, slots=True)
class Closure:
    """A store path's runtime closure as a reference graph keyed by store name."""

    root: str
    store: str
    size: dict[str, int]
    refs: dict[str, tuple[str, ...]]

    def path(self, key: str) -> str:
        """Name the absolute store path of a key.

        Returns:
            The store path.
        """
        return f"{self.store}/{key}"

    def referrers(self) -> dict[str, list[str]]:
        """Invert the reference graph.

        Returns:
            The paths referring to each key.
        """
        back: dict[str, list[str]] = defaultdict(list)
        for node, refs in self.refs.items():
            for ref in refs:
                back[ref].append(node)
        return back

    def reachable(
        self,
        *,
        removed: frozenset[str] | None = None,
        cut: frozenset[tuple[str, str]] | None = None,
    ) -> set[str]:
        """Walk the graph without removed nodes and cut edges.

        Returns:
            The keys the root still reaches.
        """
        gone = removed or frozenset()
        edges = cut or frozenset()
        seen = {self.root}
        stack = [self.root]
        while stack:
            node = stack.pop()
            for ref in self.refs[node]:
                if ref in seen or ref in gone or (node, ref) in edges:
                    continue
                seen.add(ref)
                stack.append(ref)
        return seen

    def bytes_of(self, keys: Iterable[str]) -> int:
        """Sum NAR sizes.

        Returns:
            The summed size of keys.
        """
        return sum(self.size[key] for key in keys)


def name(key: str) -> str:
    """Drop the hash of a store key.

    Returns:
        The name part.
    """
    return key[HASH_LENGTH:]


def pname(key: str) -> str:
    """Drop the hash and the version of a store key.

    Returns:
        The package name.
    """
    return VERSION.split(name(key), maxsplit=1)[0]


def run(cmd: list[str]) -> str:
    """Run a command.

    Returns:
        Its standard output.

    Raises:
        ClosureError: When the executable is missing or exits non-zero.
    """
    try:
        done = subprocess.run(  # noqa: S603 - fixed argument lists, never a shell
            cmd, check=False, capture_output=True, text=True
        )
    except FileNotFoundError as err:
        msg = f"{cmd[0]} is not on PATH; run through `just closure`"
        raise ClosureError(msg) from err
    if done.returncode != 0:
        msg = f"{' '.join(cmd[:2])} failed: {done.stderr.strip()}"
        raise ClosureError(msg)
    return done.stdout


def resolve(target: str) -> str:
    """Turn a target argument into a built store path.

    Returns:
        The store path to inspect.

    Raises:
        ClosureError: When the name is unknown or its output is not built.
    """
    if target.startswith("/"):
        return target
    if target == "current":
        return CURRENT
    expr = f'import {HERE}/targets.nix {{ all = true; flake = "path:{Path.cwd()}"; }}'
    targets = cast(
        "list[Target]",
        json.loads(run(["nix", "eval", "--impure", "--json", "--expr", expr])),
    )
    found = next((t for t in targets if t["name"] == target), None)
    if found is None:
        names = ", ".join(sorted(t["name"] for t in targets))
        msg = f"unknown target {target!r}; known: {names}"
        raise ClosureError(msg)
    if not Path(found["out"]).exists():
        msg = f"{target} is not built: nix build --no-link path:.#{found['attr']}"
        raise ClosureError(msg)
    return found["out"]


def load(target: str) -> Closure:
    """Read the closure of a target.

    Returns:
        The closure graph.
    """
    doc = cast(
        "PathInfoDoc",
        json.loads(
            run([
                "nix",
                "path-info",
                "--json",
                "--json-format",
                "2",
                "--recursive",
                resolve(target),
            ])
        ),
    )
    info = doc["info"]
    refs = {
        key: tuple(ref for ref in entry["references"] if ref != key)
        for key, entry in info.items()
    }
    referenced = {ref for targets in refs.values() for ref in targets}
    (root,) = set(info) - referenced
    return Closure(
        root=root,
        store=doc["storeDir"],
        size={key: entry["narSize"] for key, entry in info.items()},
        refs=refs,
    )


def matches(closure: Closure, query: str) -> list[str]:
    """Find the closure paths a package query names.

    A query is a full store path, a store name (``python3-3.13.18``) or a
    package name without version (``python3``).

    Returns:
        The matching keys, sorted.

    Raises:
        ClosureError: When nothing matches.
    """
    key = Path(query).name
    found = sorted(k for k in closure.size if key in {k, name(k)} or pname(k) == query)
    if not found:
        msg = f"{query!r} is not in the closure of {name(closure.root)}"
        raise ClosureError(msg)
    return found


def entry(closure: Closure, key: str, **extra: Json) -> dict[str, Json]:
    """Describe one path.

    Returns:
        Its name, NAR size and any extra fields.
    """
    return {"name": name(key), "narSize": closure.size[key], **extra}


def retained(closure: Closure) -> dict[str, int]:
    """Bytes that leave the closure if each path is removed.

    Returns:
        Retained size per key, the root excluded.
    """
    total = closure.bytes_of(closure.size)
    return {
        key: total - closure.bytes_of(closure.reachable(removed=frozenset({key})))
        for key in closure.size
        if key != closure.root
    }


def cmd_size(closure: Closure, top: int) -> dict[str, Json]:
    """Closure totals, the largest paths and the paths that retain the most.

    Returns:
        The size report.
    """
    keep = retained(closure)
    largest = sorted(closure.size, key=closure.size.__getitem__, reverse=True)
    heaviest = sorted(keep, key=keep.__getitem__, reverse=True)
    return {
        "root": closure.path(closure.root),
        "closureBytes": closure.bytes_of(closure.size),
        "paths": len(closure.size),
        "largest": [entry(closure, k) for k in largest[:top]],
        "retaining": [entry(closure, k, retained=keep[k]) for k in heaviest[:top]],
    }


def chain(closure: Closure, target: str) -> list[str]:
    """Find one shortest reference chain from the root to target.

    Returns:
        The names along the chain, root first.
    """
    parent: dict[str, str] = {}
    queue = deque([closure.root])
    seen = {closure.root}
    while queue:
        node = queue.popleft()
        for ref in closure.refs[node]:
            if ref not in seen:
                seen.add(ref)
                parent[ref] = node
                queue.append(ref)
    path = [target]
    while path[-1] != closure.root:
        path.append(parent[path[-1]])
    return [name(key) for key in reversed(path)]


def cmd_why(closure: Closure, query: str, *, precise: bool) -> dict[str, Json]:
    """Explain why each matching path is in the closure.

    Returns:
        Per match: a shortest chain from the root, its direct referrers and,
        with precise, the files holding each reference.
    """
    back = closure.referrers()
    found: list[Json] = []
    for key in matches(closure, query):
        item: dict[str, Json] = {
            **entry(closure, key),
            "chain": list[Json](chain(closure, key)),
            "referrers": list[Json](sorted(name(r) for r in back[key])),
        }
        if precise:
            text = run([
                "nix",
                "why-depends",
                "--precise",
                closure.path(closure.root),
                closure.path(key),
            ])
            item["precise"] = list[Json](text.splitlines())
        found.append(item)
    return {"root": closure.path(closure.root), "matches": found}


def cmd_savings(
    closure: Closure, queries: list[str], via: list[str], top: int
) -> dict[str, Json]:
    """Measure what dropping packages from the package lists would free.

    The references from package-set paths (``via``) to the matches are cut;
    whatever the root no longer reaches is freed. A match another package still
    uses stays, and the report names who keeps it.

    Returns:
        Freed bytes and paths, plus the referrers that keep each match.
    """
    back = closure.referrers()
    targets = [key for query in queries for key in matches(closure, query)]
    cut = frozenset(
        (parent, key)
        for key in targets
        for parent in back[key]
        if name(parent).startswith(tuple(via))
    )
    reach = closure.reachable(cut=cut)
    freed = sorted(
        set(closure.size) - reach, key=closure.size.__getitem__, reverse=True
    )
    kept = {
        name(key): sorted(
            name(p) for p in back[key] if p in reach and (p, key) not in cut
        )
        for key in targets
        if key in reach
    }
    return {
        "root": closure.path(closure.root),
        "removed": [name(key) for key in targets],
        "via": list(via),
        "freedBytes": closure.bytes_of(freed),
        "freedPaths": len(freed),
        "freed": [entry(closure, k) for k in freed[:top]],
        "keptBy": {k: list(v) for k, v in kept.items()},
    }


def cmd_dupes(closure: Closure, top: int) -> dict[str, Json]:
    """Find packages present more than once.

    ``sameName`` lists one name-version built several ways (differing inputs);
    ``versions`` lists one package at several versions. Wasted bytes are all
    copies but the largest.

    Returns:
        Both groups, sorted by wasted bytes.
    """
    by_name: dict[str, list[str]] = defaultdict(list)
    by_pname: dict[str, set[str]] = defaultdict(set)
    for key in closure.size:
        by_name[name(key)].append(key)
        by_pname[pname(key)].add(name(key))

    def group(label: str, keys: list[str]) -> dict[str, Json]:
        sizes = [closure.size[k] for k in keys]
        return {
            "name": label,
            "copies": len(keys),
            "wastedBytes": sum(sizes) - max(sizes),
            "paths": [closure.path(k) for k in sorted(keys)],
        }

    same = [group(n, keys) for n, keys in by_name.items() if len(keys) > 1]
    versions = [
        group(p, [k for n in names for k in by_name[n]])
        for p, names in by_pname.items()
        if len(names) > 1
    ]

    def ranked(groups: list[dict[str, Json]]) -> list[Json]:
        return list(
            sorted(groups, key=lambda g: cast("int", g["wastedBytes"]), reverse=True)[
                :top
            ]
        )

    return {
        "root": closure.path(closure.root),
        "sameName": ranked(same),
        "versions": ranked(versions),
    }


def cmd_graph(closure: Closure, start: str | None, depth: int) -> dict[str, Json]:
    """Walk the reference graph below a path, to a depth.

    Returns:
        Nodes with NAR and retained size, and ``[from, to]`` edges.
    """
    keep = retained(closure)
    origin = matches(closure, start)[0] if start else closure.root
    level = {origin: 0}
    queue = deque([origin])
    edges: list[Json] = []
    while queue:
        node = queue.popleft()
        if level[node] == depth:
            continue
        for ref in closure.refs[node]:
            edges.append([name(node), name(ref)])
            if ref not in level:
                level[ref] = level[node] + 1
                queue.append(ref)
    nodes: list[Json] = [
        entry(closure, k, depth=d, retained=keep.get(k, closure.bytes_of(closure.size)))
        for k, d in level.items()
    ]
    return {"root": closure.path(origin), "nodes": nodes, "edges": edges}


def cmd_diff(old: str, new: str) -> dict[str, Json]:
    """Version and size changes between two closures, from ``dix``.

    Returns:
        dix's JSON with the resolved paths.
    """
    old_path, new_path = resolve(old), resolve(new)
    report = cast(
        "dict[str, Json]",
        json.loads(run(["dix", "diff", "--output=json", old_path, new_path])),
    )
    return {"old": old_path, "new": new_path, **report}


def identity(locked: dict[str, str | int]) -> str:
    """Name the upstream a lock node pins, independent of the revision.

    Returns:
        ``<type>:<owner>/<repo>`` for forges, the URL otherwise.
    """
    if "owner" in locked:
        return f"{locked['type']}:{locked['owner']}/{locked['repo']}".lower()
    return str(locked.get("url", locked["type"]))


def cmd_inputs(lock_file: Path) -> dict[str, Json]:
    """Duplicated upstreams and per-input weight in flake.lock.

    Returns:
        Node count, upstreams locked more than once and, per root input,
        whether it follows another and how many lock nodes it brings.
    """
    lock = cast("Lock", json.loads(lock_file.read_text(encoding="utf-8")))
    nodes = lock["nodes"]
    groups: dict[str, list[Json]] = defaultdict(list)
    for node_name, node in nodes.items():
        if "locked" in node:
            locked = node["locked"]
            groups[identity(locked)].append({
                "node": node_name,
                "rev": str(locked.get("rev", locked.get("narHash", ""))),
            })

    def own(node_name: str) -> set[str]:
        seen = {node_name}
        stack = [node_name]
        while stack:
            for ref in nodes[stack.pop()].get("inputs", {}).values():
                if isinstance(ref, str) and ref not in seen:
                    seen.add(ref)
                    stack.append(ref)
        return seen

    inputs: list[Json] = []
    for input_name, ref in nodes[lock["root"]].get("inputs", {}).items():
        if isinstance(ref, list):
            inputs.append({"name": input_name, "follows": "/".join(ref), "nodes": 0})
        else:
            inputs.append({"name": input_name, "follows": None, "nodes": len(own(ref))})
    inputs.sort(
        key=lambda i: cast("int", cast("dict[str, Json]", i)["nodes"]), reverse=True
    )
    duplicates: list[Json] = [
        {"source": source, "nodes": entries}
        for source, entries in sorted(groups.items())
        if len(entries) > 1
    ]
    return {"nodes": len(nodes), "duplicates": duplicates, "inputs": inputs}


def parser() -> argparse.ArgumentParser:
    """Build the command-line interface.

    Returns:
        The parser.
    """
    top = argparse.ArgumentParser(prog="closure", description=__doc__)
    sub = top.add_subparsers(dest="command", required=True)
    target_help = "store path, 'current', or a machine/home name from targets.nix"

    size = sub.add_parser("size", help="totals, largest and most-retaining paths")
    _ = size.add_argument("target", help=target_help)
    _ = size.add_argument("--top", type=int, default=20)

    why = sub.add_parser("why", help="why a package is in the closure")
    _ = why.add_argument("target", help=target_help)
    _ = why.add_argument("package")
    _ = why.add_argument(
        "--precise", action="store_true", help="files holding references"
    )

    savings = sub.add_parser("savings", help="bytes freed by dropping packages")
    _ = savings.add_argument("target", help=target_help)
    _ = savings.add_argument("packages", nargs="+")
    _ = savings.add_argument("--via", action="append", help="package-set path prefix")
    _ = savings.add_argument("--top", type=int, default=20)

    dupes = sub.add_parser("dupes", help="packages present more than once")
    _ = dupes.add_argument("target", help=target_help)
    _ = dupes.add_argument("--top", type=int, default=20)

    graph = sub.add_parser("graph", help="reference graph below a path")
    _ = graph.add_argument("target", help=target_help)
    _ = graph.add_argument("--from", dest="start", help="package to start from")
    _ = graph.add_argument("--depth", type=int, default=1)

    diff = sub.add_parser("diff", help="version and size changes (dix)")
    _ = diff.add_argument("old", help=target_help)
    _ = diff.add_argument("new", help=target_help)

    inputs = sub.add_parser("inputs", help="duplicated and heavy flake inputs")
    _ = inputs.add_argument("--lock", type=Path, default=Path("flake.lock"))
    return top


def inspect(command: str, args: argparse.Namespace) -> dict[str, Json]:
    """Run a subcommand that reads one target's closure.

    Returns:
        Its JSON report.
    """
    closure = load(cast("str", args.target))
    match command:
        case "why":
            precise = cast("bool", args.precise)
            return cmd_why(closure, cast("str", args.package), precise=precise)
        case "savings":
            via = cast("list[str] | None", args.via) or list(PACKAGE_SETS)
            packages = cast("list[str]", args.packages)
            return cmd_savings(closure, packages, via, cast("int", args.top))
        case "graph":
            start = cast("str | None", args.start)
            return cmd_graph(closure, start, cast("int", args.depth))
        case "dupes":
            return cmd_dupes(closure, cast("int", args.top))
        case _:
            return cmd_size(closure, cast("int", args.top))


def dispatch(args: argparse.Namespace) -> dict[str, Json]:
    """Run the selected subcommand.

    Returns:
        Its JSON report.
    """
    command = cast("str", args.command)
    match command:
        case "diff":
            return cmd_diff(cast("str", args.old), cast("str", args.new))
        case "inputs":
            return cmd_inputs(cast("Path", args.lock))
        case _:
            return inspect(command, args)


def main(argv: list[str] | None = None) -> int:
    """Parse arguments, run one subcommand and print its JSON.

    Returns:
        The process exit status.
    """
    args = parser().parse_args(argv)
    try:
        report = dispatch(args)
    except ClosureError as err:
        print(json.dumps({"error": str(err)}), file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
