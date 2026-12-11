"""Drive closure.py through its CLI against a hand-built store graph.

``nix`` and ``dix`` are fakes serving fixed JSON, so every expected number is
derived by hand from GRAPH, not from the code under test.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import cast

import pytest

from conftest import shell_script

SCRIPT = Path(__file__).parents[1] / "closure.py"
STORE = "/nix/store"


def key(n: int, name: str) -> str:
    """Build a store key with a distinct 32-character hash.

    Returns:
        ``<hash>-<name>``.
    """
    return f"{str(n).rjust(32, 'x')}-{name}"


ROOT = key(1, "darwin-system-26.05")
SYSPATH = key(2, "system-path")
GIT = key(3, "git-2.54.0")
PYTHON = key(4, "python3-3.13.18")
SDK = key(5, "apple-sdk-14.4")
SHELLCHECK = key(6, "shellcheck-0.11.0-bin")
SHELLCHECK_LIB = key(7, "ShellCheck-0.11.0")
ZSTD_A = key(8, "zstd-1.5.7")
ZSTD_B = key(9, "zstd-1.5.7")
CURL_OLD = key(10, "curl-8.22.0")
CURL_NEW = key(11, "curl-8.23.0")

# ROOT -> SYSPATH -> {GIT, PYTHON, SHELLCHECK, CURL_NEW}; GIT -> {PYTHON, ZSTD_A};
# PYTHON -> {SDK, ZSTD_B}; SHELLCHECK -> SHELLCHECK_LIB; CURL_NEW -> CURL_OLD.
# The root's self-reference is real nix output and must be ignored.
GRAPH: dict[str, tuple[int, list[str]]] = {
    ROOT: (1, [SYSPATH, ROOT]),
    SYSPATH: (2, [GIT, PYTHON, SHELLCHECK, CURL_NEW]),
    GIT: (50, [PYTHON, ZSTD_A]),
    PYTHON: (100, [SDK, ZSTD_B]),
    SDK: (300, []),
    SHELLCHECK: (40, [SHELLCHECK_LIB]),
    SHELLCHECK_LIB: (60, []),
    ZSTD_A: (5, []),
    ZSTD_B: (7, []),
    CURL_NEW: (9, [CURL_OLD]),
    CURL_OLD: (8, []),
}
TOTAL = sum(size for size, _ in GRAPH.values())

NIX = """\
case "$1 $2" in
    "path-info --json") cat "$CLOSURE_JSON" ;;
    "why-depends --precise") printf '%s\\n' "$3" "└───bin/idle -> $4" ;;
    "eval --impure") cat "$TARGETS_JSON" ;;
    *) echo "unexpected nix $*" >&2; exit 9 ;;
esac
"""
DIX = """\
[ "$1 $2" = "diff --output=json" ] || exit 9
printf '{"diffs":[],"size_old":5,"size_new":5}'
"""

type Report = dict[str, object]
type Rows = list[dict[str, object]]


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """Put the fakes on PATH and their fixtures next to them.

    Returns:
        The environment for one run.
    """
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _ = shell_script(bin_dir / "nix", NIX)
    _ = shell_script(bin_dir / "dix", DIX)
    info = {k: {"narSize": s, "references": r} for k, (s, r) in GRAPH.items()}
    closure_json = tmp_path / "closure.json"
    _ = closure_json.write_text(
        json.dumps({"version": 2, "storeDir": STORE, "info": info}), encoding="utf-8"
    )
    built = tmp_path / "built"
    built.mkdir()
    targets = [
        {
            "name": "beirut",
            "attr": "darwinConfigurations.beirut.system",
            "out": str(built),
        },
        {
            "name": "solna",
            "attr": "nixosConfigurations.solna",
            "out": str(tmp_path / "no"),
        },
    ]
    targets_json = tmp_path / "targets.json"
    _ = targets_json.write_text(json.dumps(targets), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    return os.environ | {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "CLOSURE_JSON": str(closure_json),
        "TARGETS_JSON": str(targets_json),
    }


def closure(env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    """Run closure.py with the fakes.

    Returns:
        The completed process.
    """
    return subprocess.run(  # noqa: S603 - fixed interpreter and script
        [sys.executable, str(SCRIPT), *args],
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )


def ok(env: dict[str, str], *args: str) -> Report:
    """Run a subcommand that must succeed.

    Returns:
        Its JSON report.
    """
    done = closure(env, *args)
    assert done.returncode == 0, done.stderr
    return cast("Report", json.loads(done.stdout))


def error(env: dict[str, str], *args: str) -> str:
    """Run a subcommand that must fail with a JSON error and no stdout.

    Returns:
        The error message.
    """
    done = closure(env, *args)
    assert done.returncode == 1
    assert not done.stdout
    return cast("dict[str, str]", json.loads(done.stderr))["error"]


def rows(report: Report, field: str) -> Rows:
    """Read a list of objects from a report.

    Returns:
        The rows.
    """
    return cast("Rows", report[field])


def names(items: Rows, field: str = "name") -> list[object]:
    """Pick one field from each row.

    Returns:
        The values in order.
    """
    return [item[field] for item in items]


def test_size_totals_largest_and_retained(env: dict[str, str]) -> None:
    report = ok(env, "size", "current", "--top", "3")
    assert report["closureBytes"] == TOTAL
    assert report["paths"] == len(GRAPH)
    assert names(rows(report, "largest")) == [
        "apple-sdk-14.4",
        "python3-3.13.18",
        "ShellCheck-0.11.0",
    ]
    retaining = {r["name"]: r["retained"] for r in rows(report, "retaining")}
    # Removing python3 drops it, the SDK and its private zstd; system-path
    # holds everything but the root.
    assert retaining == {
        "system-path": TOTAL - 1,
        "python3-3.13.18": 100 + 300 + 7,
        "apple-sdk-14.4": 300,
    }


def test_savings_python_frees_nothing_because_git_keeps_it(env: dict[str, str]) -> None:
    report = ok(env, "savings", "current", "python3")
    assert report["freedBytes"] == 0
    assert report["freedPaths"] == 0
    assert report["keptBy"] == {"python3-3.13.18": ["git-2.54.0"]}


def test_savings_shellcheck_frees_its_private_tree(env: dict[str, str]) -> None:
    report = ok(env, "savings", "current", "shellcheck")
    assert report["removed"] == ["shellcheck-0.11.0-bin"]
    assert report["freedBytes"] == 40 + 60
    assert names(rows(report, "freed")) == [
        "ShellCheck-0.11.0",
        "shellcheck-0.11.0-bin",
    ]
    assert report["keptBy"] == {}


def test_savings_cuts_only_the_named_package_sets(env: dict[str, str]) -> None:
    report = ok(env, "savings", "current", "shellcheck", "--via", "home-manager-path")
    assert report["freedBytes"] == 0
    assert report["keptBy"] == {"shellcheck-0.11.0-bin": ["system-path"]}


def test_why_gives_chain_referrers_and_precise_files(env: dict[str, str]) -> None:
    (match,) = rows(ok(env, "why", "current", "apple-sdk"), "matches")
    assert match["chain"] == [
        "darwin-system-26.05",
        "system-path",
        "python3-3.13.18",
        "apple-sdk-14.4",
    ]
    assert match["referrers"] == ["python3-3.13.18"]
    assert "precise" not in match
    report = ok(env, "why", f"{STORE}/{ROOT}", f"{STORE}/{SDK}", "--precise")
    (match,) = rows(report, "matches")
    assert match["precise"] == [f"{STORE}/{ROOT}", f"└───bin/idle -> {STORE}/{SDK}"]


def test_dupes_separate_rebuilds_from_versions(env: dict[str, str]) -> None:
    report = ok(env, "dupes", "current")
    (same,) = rows(report, "sameName")
    assert (same["name"], same["copies"], same["wastedBytes"]) == ("zstd-1.5.7", 2, 5)
    (versions,) = rows(report, "versions")
    assert (versions["name"], versions["copies"], versions["wastedBytes"]) == (
        "curl",
        2,
        8,
    )


def test_graph_respects_start_and_depth(env: dict[str, str]) -> None:
    report = ok(env, "graph", "current", "--from", "python3", "--depth", "1")
    assert report["root"] == f"{STORE}/{PYTHON}"
    assert sorted(cast("list[str]", names(rows(report, "nodes")))) == [
        "apple-sdk-14.4",
        "python3-3.13.18",
        "zstd-1.5.7",
    ]
    assert report["edges"] == [
        ["python3-3.13.18", "apple-sdk-14.4"],
        ["python3-3.13.18", "zstd-1.5.7"],
    ]
    report = ok(env, "graph", "current", "--depth", "0")
    (node,) = rows(report, "nodes")
    assert (node["name"], node["retained"]) == ("darwin-system-26.05", TOTAL)
    assert report["edges"] == []
    # python3 is reached from system-path and from git: two edges, one node.
    report = ok(env, "graph", "current", "--depth", "3")
    edges = cast("list[list[str]]", report["edges"])
    assert ["system-path", "python3-3.13.18"] in edges
    assert ["git-2.54.0", "python3-3.13.18"] in edges
    assert names(rows(report, "nodes")).count("python3-3.13.18") == 1
    assert len(rows(report, "nodes")) == len(GRAPH)


def test_targets_resolve_by_name_and_never_build(env: dict[str, str]) -> None:
    assert ok(env, "size", "beirut")["paths"] == len(GRAPH)
    message = error(env, "size", "solna")
    assert "solna is not built" in message
    assert "nix build --no-link path:.#nixosConfigurations.solna" in message
    message = error(env, "size", "nowhere")
    assert "unknown target 'nowhere'; known: beirut, solna" in message


def test_failures_are_json_errors(env: dict[str, str]) -> None:
    assert "'nope' is not in the closure" in error(env, "why", "current", "nope")
    missing = env | {"CLOSURE_JSON": "/missing"}
    assert "nix path-info failed" in error(missing, "size", "current")
    no_dix = env | {"PATH": "/nonexistent"}
    assert "dix is not on PATH" in error(no_dix, "diff", "/a", "/b")


def test_diff_merges_dix_json_with_resolved_paths(env: dict[str, str]) -> None:
    report = ok(env, "diff", "current", "/nix/store/old")
    assert report["old"] == "/run/current-system"
    assert report["new"] == "/nix/store/old"
    assert report["size_new"] == 5


def test_inputs_finds_duplicate_upstreams_and_follows(
    env: dict[str, str], tmp_path: Path
) -> None:
    lock = {
        "root": "root",
        "nodes": {
            "root": {
                "inputs": {"nixpkgs": ["clan", "nixpkgs"], "clan": "clan", "hm": "hm"}
            },
            "clan": {
                "inputs": {"nixpkgs": "nixpkgs", "self": ["clan"]},
                "locked": {"type": "git", "url": "https://git.clan.lol/clan/clan-core"},
            },
            "nixpkgs": {
                "locked": {
                    "type": "github",
                    "owner": "NixOS",
                    "repo": "nixpkgs",
                    "rev": "r1",
                }
            },
            "hm": {
                "inputs": {"nixpkgs": "nixpkgs_2"},
                "locked": {
                    "type": "github",
                    "owner": "nix-community",
                    "repo": "home-manager",
                },
            },
            "nixpkgs_2": {
                "locked": {
                    "type": "github",
                    "owner": "nixos",
                    "repo": "nixpkgs",
                    "rev": "r2",
                }
            },
        },
    }
    _ = (tmp_path / "flake.lock").write_text(json.dumps(lock), encoding="utf-8")
    report = ok(env, "inputs")
    assert report["nodes"] == 5
    (dupe,) = rows(report, "duplicates")
    assert dupe["source"] == "github:nixos/nixpkgs"
    assert sorted(cast("list[str]", names(cast("Rows", dupe["nodes"]), "node"))) == [
        "nixpkgs",
        "nixpkgs_2",
    ]
    inputs = {i["name"]: i for i in rows(report, "inputs")}
    assert inputs["nixpkgs"]["follows"] == "clan/nixpkgs"
    assert inputs["clan"]["nodes"] == 2
    assert inputs["hm"]["nodes"] == 2


def test_cli_requires_a_subcommand(env: dict[str, str]) -> None:
    done = closure(env)
    assert done.returncode == 2
    assert "usage:" in done.stderr
