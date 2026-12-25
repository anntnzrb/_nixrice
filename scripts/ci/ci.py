"""The CI and `just` gates of this flake, one subcommand per former shell script.

Every entry runs through the nixpkgs interpreter:
``nix run --inputs-from path:. nixpkgs#python3 -- scripts/ci/ci.py <sub>``.
jq/awk/sort/comm/grep pipelines are plain Python; temporary state is removed
by try/finally plus signal handlers instead of the sourced cleanup.sh trap.
"""

from __future__ import annotations

import difflib
import importlib.abc
import importlib.machinery
import importlib.util
import json
import os
import platform
import shutil
import signal
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, NoReturn, cast

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Sequence

HERE = Path(__file__).resolve().parent
CACHE = "https://anntnzrb.cachix.org"
LINUX = "x86_64-linux"
PYTHON_CHECKS = ("python", "python-ai")
LIMIT = 40

type Json = str | int | float | bool | list[Json] | dict[str, Json] | None
type JsonObject = dict[str, Json]


def parse_json(raw: str) -> Json:
    """Decode JSON text.

    Returns:
        The decoded value.
    """
    return cast("Json", json.loads(raw))


def json_list(raw: str) -> list[JsonObject]:
    """Decode JSON text as a list of objects.

    Returns:
        The decoded objects.
    """
    return cast("list[JsonObject]", json.loads(raw))


def run(cmd: Sequence[str], *, env: dict[str, str] | None = None) -> None:
    """Run a command, exiting with its status when it fails.

    Raises:
        SystemExit: With the command's exit status when it fails.
    """
    completed = subprocess.run(  # noqa: S603 - fixed argument lists, never a shell
        list(cmd), check=False, env=env
    )
    if completed.returncode != 0:
        raise SystemExit(completed.returncode)


def capture(cmd: Sequence[str]) -> subprocess.CompletedProcess[str]:
    """Run a command with captured output, exiting when it fails.

    Returns:
        The completed process.

    Raises:
        SystemExit: With the command's exit status when it fails.
    """
    done = subprocess.run(  # noqa: S603 - fixed argument lists, never a shell
        list(cmd), check=False, capture_output=True, text=True
    )
    if done.returncode != 0:
        _ = sys.stderr.write(done.stderr)
        raise SystemExit(done.returncode)
    return done


def nix_eval(expr: str, *options: str, raw: bool = False) -> str:
    """Evaluate a nix expression and return its stdout.

    Returns:
        The standard output of the evaluation.
    """
    fmt = "--raw" if raw else "--json"
    return capture(["nix", "eval", "--impure", fmt, *options, "--expr", expr]).stdout


def eval_targets(flake: str, *, all_targets: bool = False) -> list[JsonObject]:
    """Evaluate targets.nix for a flake reference.

    Returns:
        The target objects.
    """
    everything = "all = true; " if all_targets else ""
    expr = f'import {HERE}/targets.nix {{ {everything}flake = "{flake}"; }}'
    return json_list(nix_eval(expr, "--option", "eval-cache", "false"))


def compact(data: object) -> str:
    """Serialize JSON the way ``jq -c`` does.

    Returns:
        One compact line.
    """
    return json.dumps(data, separators=(",", ":"))


def uncached_lines(lines: list[str]) -> list[str]:
    """Keep the target lines whose output is missing from the binary cache.

    Returns:
        The compact target objects without a narinfo in the cache.
    """
    missing: list[str] = []
    for line in lines:
        if not line.strip():
            continue
        target = cast("dict[str, Json]", parse_json(line))
        store_hash = Path(str(target["out"])).name[:32]
        found = subprocess.run(  # noqa: S603 - fixed curl argv
            ["curl", "-fsS", "-o", os.devnull, f"{CACHE}/{store_hash}.narinfo"],  # noqa: S607 - curl from PATH
            check=False,
            capture_output=True,
        )
        if found.returncode != 0:
            missing.append(compact(target))
    return missing


def cmd_uncached(_argv: list[str]) -> int:
    """Filter compact target objects on stdin down to the uncached ones.

    Returns:
        Zero.
    """
    for line in uncached_lines(sys.stdin.read().splitlines()):
        print(line)
    return 0


def cmd_build_plan(_argv: list[str]) -> int:
    """Print the matrix of cached-missing targets as compact JSON.

    Returns:
        Zero.
    """
    targets = eval_targets(f"git+file://{Path.cwd()}")
    runners = {"x86_64-linux": "ubuntu-latest", "aarch64-darwin": "macos-latest"}
    missing = [
        {
            "name": t["name"],
            "attr": t["attr"],
            "os": runners[str(t["system"])],
        }
        for t in (
            cast("dict[str, Json]", parse_json(line))
            for line in uncached_lines([compact(t) for t in targets])
        )
    ]
    print(compact(missing))
    return 0


def cmd_build(argv: list[str]) -> int:
    """Build flake attributes, defaulting to every target of this system.

    Returns:
        Zero.
    """
    flake = f"git+file://{Path.cwd()}"
    attrs = argv
    if not attrs:
        expr = (
            'builtins.concatStringsSep " " (map (t: t.attr) (builtins.filter '
            f"(t: t.system == builtins.currentSystem) (import {HERE}/targets.nix "
            f'{{ flake = "{flake}"; }})))'
        )
        attrs = nix_eval(expr, raw=True).split()
    run([
        "nix",
        "build",
        "--keep-going",
        "--no-link",
        "--print-build-logs",
        *[f"{flake}#{attr}" for attr in attrs],
    ])
    return 0


def probe_parts() -> int:
    """Read the probe shard count from parts.nix.

    Returns:
        The number of home-probe shards.
    """
    return int((HERE / "parts.nix").read_text(encoding="utf-8").strip())


def default_workers(memory_mib: int) -> int:
    """Use one worker per core, but no more than half of physical memory holds.

    Each nix-eval-jobs worker may grow to ``memory_mib`` before it restarts, so
    one per core on a host with less memory than cores times that limit drives
    the kernel OOM killer into unrelated services. The other half stays free
    for the evaluator's parent, the Nix daemon and the host's own services.

    Returns:
        The worker count, at least one.
    """
    cores = os.cpu_count() or 1
    total = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    return max(1, min(cores, total // 2 // (memory_mib * 1024 * 1024)))


def unknown(arg: str) -> NoReturn:
    """Reject an invalid probe target.

    Raises:
        SystemExit: Always, with status 2.
    """
    print(f"unknown probe target: {arg}", file=sys.stderr)
    raise SystemExit(2)


def validate_target(arg: str) -> tuple[str | None, str]:
    """Validate a probe target argument.

    Returns:
        The target (None when empty) and the part as a nix literal.
    """
    plain = ("", "nixos-probe", "darwin-probe", "home-probe", "home-darwin-probe")
    if arg in plain:
        return (arg or None), "null"
    for prefix in ("home-probe/", "home-darwin-probe/"):
        if arg.startswith(prefix):
            part = arg[len(prefix) :]
            if not part.isdigit() or int(part) >= probe_parts():
                unknown(arg)
            return arg[: len(prefix) - 1], part
    unknown(arg)


def probe_output(root: Path, arg: str) -> str:
    """Run nix-eval-jobs for one probe target against a copy of the tree.

    Returns:
        The sorted ``probe.<attr> <drvPath|eval-error>`` rows.

    Raises:
        SystemExit: With the evaluator's exit status when it fails.
    """
    target, part = validate_target(arg)
    src = Path(os.path.realpath(root))
    with tempfile.TemporaryDirectory() as tmpdir:
        tree = Path(os.path.realpath(Path(tmpdir) / "tree"))
        # Every worker re-reads the flake, and other tools create and delete
        # files in .git meanwhile, so evaluate a copy of the tree without it.
        _ = shutil.copytree(
            src, tree, ignore=shutil.ignore_patterns(".git"), symlinks=True
        )
        flake = f"path:{tree}"
        memory = os.environ.get("PROBE_MAX_MEMORY") or "2048"
        workers = os.environ.get("PROBE_WORKERS") or str(default_workers(int(memory)))
        expr = f'import {HERE}/probes.nix {{ flake = "{flake}"; }}'
        if target is not None:
            expr = (
                f'import {HERE}/probes.nix {{ flake = "{flake}"; '
                f"target = {json.dumps(target)}; part = {part}; }}"
            )
        args = [
            "--workers",
            workers,
            "--max-memory-size",
            memory,
            "--force-recurse",
            "--impure",
            "--expr",
            expr,
        ]
        if shutil.which("nix-eval-jobs"):
            cmd = ["nix-eval-jobs", *args]
        else:
            cmd = [
                "nix",
                "run",
                "--option",
                "eval-cache",
                "false",
                "--no-write-lock-file",
                "--inputs-from",
                flake,
                "nixpkgs#nix-eval-jobs",
                "--",
                *args,
            ]
        done = subprocess.run(  # noqa: S603 - fixed argument list
            cmd, check=False, capture_output=True, text=True
        )
        if done.returncode != 0:
            _ = sys.stderr.write(done.stderr)
            raise SystemExit(done.returncode)
        rows: list[str] = []
        for line in done.stdout.splitlines():
            if not line.strip():
                continue
            job = cast("dict[str, Json]", parse_json(line))
            if "error" in job:
                rows.append(f"probe.{job['attr']} eval-error")
            elif "drvPath" in job:
                rows.append(f"probe.{job['attr']} {job['drvPath']}")
        return "\n".join(sorted(rows)) + "\n"


def cmd_probe(argv: list[str]) -> int:
    """Print the probe evaluation rows of a tree for one target.

    Returns:
        Zero.
    """
    root = Path(argv[0]) if argv else Path()
    arg = argv[1] if len(argv) > 1 else ""
    _ = sys.stdout.write(probe_output(root, arg))
    return 0


def cmd_check_probes(argv: list[str]) -> int:
    """Fail when probe eval errors differ from tests/probe-errors.txt.

    Returns:
        Zero on match, one on mismatch.
    """
    root = Path(argv[0]) if argv else Path()
    arg = argv[1] if len(argv) > 1 else ""
    out = probe_output(root, arg)
    rows = [line.split(" ", 1) for line in out.splitlines() if line.strip()]
    ran = {row[0] for row in rows}
    errors_file = (root / "tests/probe-errors.txt").read_text(encoding="utf-8")
    expected = [line for line in errors_file.splitlines() if line in ran]
    actual = [row[0] for row in rows if len(row) > 1 and row[1] == "eval-error"]
    if expected != actual:
        diff = difflib.unified_diff(expected, actual, lineterm="")
        _ = sys.stdout.write("\n".join(diff) + "\n")
        return 1
    return 0


def cmd_probe_plan(_argv: list[str]) -> int:
    """Print the probe shard matrix as compact JSON.

    Returns:
        Zero.
    """
    parts = int(nix_eval(f"toString (import {HERE}/parts.nix)", raw=True))
    names = ["nixos-probe", "darwin-probe"]
    names += [f"home-probe/{part}" for part in range(parts)]
    names += [f"home-darwin-probe/{part}" for part in range(parts)]
    print(compact([{"target": name} for name in names]))
    return 0


def cmd_deploy_spec(_argv: list[str]) -> int:
    """Print the cachix-deploy spec; fail when an agent is not cached.

    Returns:
        Zero when every agent is cached, one otherwise.
    """
    expr = f'import {HERE}/deploy-targets.nix {{ flake = "git+file://{Path.cwd()}"; }}'
    targets = json_list(nix_eval(expr))
    missing = uncached_lines([compact(t) for t in targets])
    if missing:
        print("deploy-spec: not in the binary cache:", file=sys.stderr)
        print("\n".join(missing), file=sys.stderr)
        return 1
    agents = {str(t["name"]): t["out"] for t in targets}
    print(compact({"agents": agents}))
    return 0


def snapshot_rows(tree: Path, kinds: list[str]) -> str:
    """List every target drvPath of a tree, grouped by kind in argument order.

    Returns:
        ``<kind>.<name> <drvPath>`` rows.
    """
    flake = f"path:{os.path.realpath(tree)}"
    # eval-cache must stay off: path: flakes hash only the file list, not file
    # contents, so working-tree edits would not invalidate cached evals.
    targets = eval_targets(flake, all_targets=True)

    def kind(target: dict[str, Json]) -> str:
        return str(target["attr"]).split(".")[0].removesuffix("Configurations")

    ordered = sorted(targets, key=lambda t: str(t["attr"]))
    rows = [
        f"{kind(t)}.{t['name']} {t['drvPath']}"
        for wanted in kinds
        for t in ordered
        if kind(t) == wanted
    ]
    return "\n".join(rows) + ("\n" if rows else "")


def cmd_snap(argv: list[str]) -> int:
    """Print the machine/home drvPaths of a tree.

    Returns:
        Zero.
    """
    tree = Path(argv[0]) if argv else Path()
    kinds = argv[1:] or ["nixos", "darwin", "home"]
    _ = sys.stdout.write(snapshot_rows(tree, kinds))
    return 0


@contextmanager
def base_worktree(tmp: Path, ref: str) -> Generator[Path]:
    """Check out ref as a detached worktree, removed on exit and on signals.

    Yields:
        The worktree path.
    """
    base = tmp / "base"

    def remove() -> None:
        _ = subprocess.run(  # noqa: S603 - fixed git argv
            ["git", "worktree", "remove", "--force", str(base)],  # noqa: S607 - git from PATH
            check=False,
            capture_output=True,
        )

    def handler(signum: int) -> None:
        for number in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
            _ = signal.signal(number, signal.SIG_DFL)
        remove()
        shutil.rmtree(tmp, ignore_errors=True)
        os.kill(os.getpid(), signum)

    previous = {
        number: signal.signal(number, lambda s, _f: handler(s))
        for number in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM)
    }
    run(["git", "worktree", "add", "--detach", "--quiet", str(base), ref])
    try:
        yield base
    finally:
        for number, restore in previous.items():
            _ = signal.signal(number, restore)
        remove()


def cmd_drvdiff(argv: list[str]) -> int:
    """Diff snapshot and probe output of the tree against a ref.

    Returns:
        Zero when identical, one on any difference.
    """
    ref = argv[0] if argv else "HEAD"
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        with base_worktree(tmp, ref) as base:
            before = snapshot_rows(base, []) + probe_output(base, "")
        after = snapshot_rows(Path(), []) + probe_output(Path(), "")
        diff = difflib.unified_diff(
            before.splitlines(), after.splitlines(), lineterm=""
        )
        _ = sys.stdout.write("\n".join(diff) + ("\n" if before != after else ""))
        return 0 if before == after else 1


def scalar_text(value: Json) -> str:
    """Render a scalar the way jq ``tostring`` does with newlines masked.

    Returns:
        The rendered scalar.
    """
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    return str(value).replace("\n", "\\n")


def flatten(data: Json) -> list[str]:
    """Flatten a fingerprint like jq ``paths(scalars)`` rows.

    Returns:
        ``<machine> <path> = <value>`` rows with store hashes already masked.
    """
    rows: list[str] = []

    def walk(path: list[str | int], value: Json) -> None:
        if isinstance(value, dict):
            for key, child in value.items():
                walk([*path, key], child)
        elif isinstance(value, list):
            for index, child in enumerate(value):
                walk([*path, index], child)
        else:
            machine = str(path[0])
            rest = ".".join(
                "[]" if isinstance(part, int) else str(part) for part in path[1:]
            )
            rows.append(f"{machine} {rest} = {scalar_text(value)}")

    for key, value in cast("dict[str, Json]", data).items():
        walk([key], value)
    return sorted(set(rows))


def flat(tree: Path) -> list[str]:
    """Evaluate fingerprint.nix for a tree and flatten it.

    Returns:
        The sorted rows; exits with the eval output on stderr when it fails.

    Raises:
        SystemExit: Status 1 when the evaluation fails.
    """
    expr = (
        f'import {HERE}/fingerprint.nix {{ flake = builtins.getFlake "path:{tree}"; }}'
    )
    done = subprocess.run(  # noqa: S603 - fixed nix argv
        ["nix", "eval", "--impure", "--json", "--expr", expr],  # noqa: S607 - nix from PATH
        check=False,
        capture_output=True,
        text=True,
    )
    if done.returncode != 0:
        _ = sys.stderr.write(done.stderr)
        raise SystemExit(1)
    return flatten(parse_json(done.stdout))


def diff_rows(before: list[str], after: list[str]) -> list[str]:
    """Diff two row sets re-signed as ``- ``/``+ `` lines.

    Returns:
        The signed rows sorted by machine, stable in original diff order.
    """
    rows = [
        (line[0], line[2:])
        for line in difflib.ndiff(before, after)
        if line.startswith(("- ", "+ "))
    ]
    rows.sort(key=lambda row: row[1].split(" ")[0])
    return [f"{sign} {text}" for sign, text in rows]


def report_diff(before: list[str], after: list[str]) -> str:
    """Render fingerprint diff rows as per-machine markdown sections.

    Returns:
        Markdown with at most LIMIT rows per machine and a hidden-row count.
    """
    rows = diff_rows(before, after)
    out: list[str] = []
    last = ""
    shown = 0
    hidden = 0
    for line in rows:
        sign, machine, rest = line.split(" ", 2)
        if machine != last:
            if hidden:
                out.append(f"- ... and {hidden} more")
            out.append(f"\n### {machine}\n")
            last = machine
            shown = 0
            hidden = 0
        if shown < LIMIT:
            out.append(f"- `{sign} {rest}`")
            shown += 1
        else:
            hidden += 1
    if hidden:
        out.append(f"- ... and {hidden} more")
    return "\n".join(out) + ("\n" if out else "")


def cmd_report(argv: list[str]) -> int:
    """Print what a ref-to-worktree change does to each machine and home.

    Returns:
        Zero.
    """
    spec = cast(
        "importlib.machinery.ModuleSpec",
        importlib.util.spec_from_file_location("drvchanges", HERE / "drvchanges.py"),
    )
    loader = cast("importlib.abc.Loader", spec.loader)
    drvchanges = importlib.util.module_from_spec(spec)
    loader.exec_module(drvchanges)

    ref = argv[0] if argv else "HEAD"
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        with base_worktree(tmp, ref) as base:
            before_rows = flat(base)
            before_targets = nix_eval(
                f'import {HERE}/targets.nix {{ all = true; flake = "path:{base}"; }}',
                "--option",
                "eval-cache",
                "false",
            )
        after_rows = flat(Path.cwd())
        after_targets = nix_eval(
            f'import {HERE}/targets.nix {{ all = true; flake = "path:{Path.cwd()}"; }}',
            "--option",
            "eval-cache",
            "false",
        )
        _ = sys.stdout.write(report_diff(before_rows, after_rows))
        before_file = tmp / "before.json"
        after_file = tmp / "after.json"
        _ = before_file.write_text(before_targets, encoding="utf-8")
        _ = after_file.write_text(after_targets, encoding="utf-8")
        # The values above mask store hashes, so a rebuilt script is invisible
        # there; compare derivations by their own content.
        main = cast("Callable[[list[str]], int]", drvchanges.main)
        return main([str(before_file), str(after_file)])


NIX_OPTIONS = ("--option", "eval-cache", "false", "--no-write-lock-file")


def check_flake() -> None:
    """Check the lock file, then every flake output except the Python checks."""
    run(
        [
            "nix",
            "run",
            *NIX_OPTIONS,
            "--inputs-from",
            "path:.",
            "nixpkgs#flake-checker",
            "--",
            "--check-owner",
            "--check-supported",
            "--fail-mode",
            "--no-telemetry",
            "--nixpkgs-keys",
            "nixpkgs,nixpkgs-unstable",
        ],
        env=dict(os.environ, NIX_FLAKE_CHECKER_CHECK_OUTDATED="false"),
    )
    no_ifd = ("--option", "allow-import-from-derivation", "false")
    if platform.system() != "Linux":
        run([
            "nix",
            "flake",
            "check",
            *NIX_OPTIONS,
            *no_ifd,
            "--print-build-logs",
            "path:.",
        ])
        return
    run([
        "nix",
        "flake",
        "check",
        *NIX_OPTIONS,
        *no_ifd,
        "--print-build-logs",
        "--all-systems",
        "--no-build",
        "path:.",
    ])
    names = capture([
        "nix",
        "eval",
        *NIX_OPTIONS,
        "--json",
        f"path:.#checks.{LINUX}",
        "--apply",
        "builtins.attrNames",
    ]).stdout
    run([
        "nix",
        "build",
        *NIX_OPTIONS,
        *no_ifd,
        "--no-link",
        "--print-build-logs",
        *[
            f"path:.#checks.{LINUX}.{name}"
            for name in cast("list[str]", json.loads(names))
            if name not in PYTHON_CHECKS
        ],
    ])


def check_hosts() -> None:
    """Evaluate every darwin machine and home, which `nix flake check` skips."""
    _ = snapshot_rows(Path(), ["darwin", "home"])


def check_python(name: str) -> None:
    """Build one of the Python checks, which exist only on x86_64-linux."""
    run([
        "nix",
        "build",
        *NIX_OPTIONS,
        "--no-link",
        "--print-build-logs",
        f"path:.#checks.{LINUX}.{name}",
    ])


def check_vars() -> None:
    """Check that every machine's generated vars exist and are valid."""
    run([
        "nix",
        "run",
        *NIX_OPTIONS,
        "--inputs-from",
        "path:.",
        "clan-core#clan-cli",
        "--",
        "vars",
        "check",
        "--flake",
        "path:.",
    ])


CHECKS = {
    "flake": check_flake,
    "hosts": check_hosts,
    **{name: partial(check_python, name) for name in PYTHON_CHECKS},
    "vars": check_vars,
}


def cmd_check(argv: list[str]) -> int:
    """Run the named parts of the check gate, or all of them.

    Returns:
        Zero, two when a part does not exist.
    """
    if unknown_parts := [part for part in argv if part not in CHECKS]:
        print(f"unknown check: {' '.join(unknown_parts)}", file=sys.stderr)
        return 2
    for part in argv or CHECKS:
        CHECKS[part]()
    return 0


def cmd_wsl_image(argv: list[str]) -> int:
    """Build the NixOS-WSL tarball of a machine and check the size limit.

    Returns:
        Zero, one when the image exceeds the release asset limit.
    """
    machine, out = argv
    limit = 2 * 1024 * 1024 * 1024
    done = capture([
        "nix",
        "build",
        "--no-link",
        "--print-out-paths",
        "--print-build-logs",
        f"path:{Path.cwd()}#nixosConfigurations.{machine}.config.system.build.tarballBuilder",
    ])
    builder = done.stdout.strip().splitlines()[-1]
    run(["sudo", f"{builder}/bin/nixos-wsl-tarball-builder", out])
    run(["sudo", "chown", f"{os.getuid()}:{os.getgid()}", out])
    size = Path(out).stat().st_size
    print(f"{out}: {size} bytes")
    if size >= limit:
        print(f"{out} exceeds the 2 GiB GitHub release asset limit", file=sys.stderr)
        return 1
    return 0


def cmd_admins(_argv: list[str]) -> int:
    """Reconcile the owner's sops age keys with the admin machines' keys.

    Returns:
        Zero.
    """
    root = Path(capture(["git", "rev-parse", "--show-toplevel"]).stdout.strip())
    os.chdir(root)
    expr = f"""
  let
    flake = builtins.getFlake "path:{root}";
    liberion = import {root}/lib {{
      inherit (flake.inputs.nixpkgs) lib;
      root = {root};
    }};
  in
  {{
    inherit (liberion.identity) user;
    keys = liberion.adminAgeKeys flake.clan.inventory.machines;
  }}"""
    want = cast("dict[str, Json]", parse_json(nix_eval(expr)))
    user = str(want["user"])
    need = sorted(cast("list[str]", want["keys"]))
    key_file = root / "sops/users" / user / "key.json"
    have = sorted(
        str(entry["publickey"])
        for entry in cast(
            "list[dict[str, Json]]",
            parse_json(key_file.read_text(encoding="utf-8")),
        )
    )
    env = dict(os.environ, CLAN_NO_COMMIT="1")
    for key in need:
        if key not in have:
            run(
                ["clan", "secrets", "users", "add-key", user, "--age-key", key], env=env
            )
    for key in have:
        if key not in need:
            run(
                ["clan", "secrets", "users", "remove-key", user, "--age-key", key],
                env=env,
            )
    run(["clan", "vars", "fix"], env=env)
    return 0


def main(argv: list[str] | None = None) -> int:
    """Dispatch one ci subcommand.

    Returns:
        The process exit status.
    """
    args = sys.argv[1:] if argv is None else argv
    commands = {
        "admins": cmd_admins,
        "build": cmd_build,
        "build-plan": cmd_build_plan,
        "check": cmd_check,
        "probes": cmd_check_probes,
        "deploy-spec": cmd_deploy_spec,
        "drvdiff": cmd_drvdiff,
        "probe": cmd_probe,
        "probe-plan": cmd_probe_plan,
        "report": cmd_report,
        "snap": cmd_snap,
        "uncached": cmd_uncached,
        "wsl-image": cmd_wsl_image,
    }
    command = args[0] if args else ""
    if command not in commands:
        names = " ".join(sorted(commands))
        print(f"usage: ci.py <{names}> [args]", file=sys.stderr)
        return 2
    return commands[command](args[1:])


if __name__ == "__main__":
    raise SystemExit(main())
