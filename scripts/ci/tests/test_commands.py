"""Drive every ci.py subcommand through its CLI with fake executables on PATH."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest

if TYPE_CHECKING:
    from collections.abc import Callable
    from contextlib import AbstractContextManager

SCRIPT = Path(__file__).parents[1] / "ci.py"

TARGETS = [
    {
        "name": "solna",
        "attr": "nixosConfigurations.solna.config.system.build.toplevel",
        "system": "x86_64-linux",
        "drvPath": "/nix/store/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa-solna.drv",
        "out": "/nix/store/bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb-solna",
    },
    {
        "name": "air",
        "attr": "darwinConfigurations.air.system",
        "system": "aarch64-darwin",
        "drvPath": "/nix/store/cccccccccccccccccccccccccccccccc-air.drv",
        "out": "/nix/store/dddddddddddddddddddddddddddddddd-air",
    },
]

# Emits the fixture targets for targets.nix deploy-targets.nix evals, the raw
# attr list when asked for build attrs, the fingerprint when it mentions
# fingerprint.nix, and a no-op for everything else.
NIX_MOCK = """\
expr=
out_paths=
raw=
for last; do :; done
while [ "$#" -gt 0 ]; do
    case "$1" in
        --expr)
            expr="$2"
            shift 2
            ;;
        --raw)
            raw=1
            shift
            ;;
        --print-out-paths)
            out_paths=1
            shift
            ;;
        *)
            shift
            ;;
    esac
done
printf '%s\\n' "$expr" >>"${MOCK_LOG}"
case "${expr}" in
    *concatStringsSep*)
        printf '%s' 'nixosConfigurations.solna.config.system.build.toplevel'
        ;;
    *fingerprint.nix*)
        printf '{"fingerprint":{"mach":{"key":"value"}},"targets":%s}' \\
            "$(cat "${MOCK_TARGETS}")"
        ;;
    *targets.nix* | *deploy-targets.nix*)
        cat "${MOCK_TARGETS}"
        ;;
    *rev-parse* | *adminAgeKeys*)
        printf '%s' "${MOCK_ADMINS:-{\\"user\\":\\"annt\\",\\"keys\\":[\\"age1new\\"]}}"
        ;;
esac
if [ -n "${out_paths}" ]; then
    printf '%s\\n' /tmp/builder
fi
exit 0
"""

CURL_MOCK = """\
case "$*" in
    *bbbbbbbb*) exit 22 ;;
esac
exit 0
"""


def write_mock(bin_dir: Path, name: str, body: str) -> None:
    """Write one executable mock into bin_dir."""
    import conftest  # noqa: PLC0415 - pytest root fixture helpers

    _ = conftest.shell_script(bin_dir / name, body)


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """Build a PATH of fakes: nix answers fixture evals, curl fakes the cache.

    Returns:
        The environment for one subprocess run.
    """
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    write_mock(bin_dir, "nix", NIX_MOCK)
    write_mock(bin_dir, "curl", CURL_MOCK)
    targets_file = tmp_path / "targets.json"
    _ = targets_file.write_text(json.dumps(TARGETS), encoding="utf-8")
    result = dict(os.environ)
    result["PATH"] = f"{bin_dir}{os.pathsep}{result['PATH']}"
    result["MOCK_LOG"] = str(tmp_path / "mock.log")
    result["MOCK_TARGETS"] = str(targets_file)
    Path(result["MOCK_LOG"]).touch()
    monkeypatch.chdir(tmp_path)
    return result


def ci(
    env: dict[str, str], *args: str, stdin: str = ""
) -> subprocess.CompletedProcess[str]:
    """Run ci.py inside the fake environment.

    Returns:
        The completed process.
    """
    return subprocess.run(  # noqa: S603 - fixed interpreter and script
        [sys.executable, str(SCRIPT), *args],
        check=False,
        capture_output=True,
        text=True,
        input=stdin,
        env=env,
    )


def test_uncached_filters_only_cache_misses(env: dict[str, str]) -> None:
    lines = "\n".join(json.dumps(t, separators=(",", ":")) for t in TARGETS)
    done = ci(env, "uncached", stdin=lines + "\n\n")
    assert done.returncode == 0
    rows = done.stdout.strip().splitlines()
    assert len(rows) == 1
    assert cast("dict[str, str]", json.loads(rows[0]))["name"] == "solna"


def test_build_uncached_builds_only_cache_misses(env: dict[str, str]) -> None:
    write_mock(
        Path(env["PATH"].split(os.pathsep)[0]),
        "nix",
        (
            'printf \'%s\\n\' "$*" >>"${MOCK_LOG}"\n'
            'if [ "$1" = eval ]; then printf "%s\\n" "${MOCK_TARGET}"; fi\n'
            'if [ "$1" = build ]; then exit "${MOCK_BUILD:-0}"; fi\n'
        ),
    )
    missing, cached = (
        json.dumps({"drvPath": target["drvPath"], "out": target["out"]})
        for target in TARGETS
    )
    log = Path(env["MOCK_LOG"])

    done = ci(env | {"MOCK_TARGET": cached}, "build-uncached", "x")
    assert done.returncode == 0, done.stderr
    assert "x is already cached" in done.stdout
    assert "build " not in log.read_text(encoding="utf-8")

    done = ci(env | {"MOCK_TARGET": missing}, "build-uncached", "x")
    assert done.returncode == 0, done.stderr
    assert f"{TARGETS[0]['drvPath']}^*" in log.read_text(encoding="utf-8")

    done = ci(env | {"MOCK_TARGET": missing, "MOCK_BUILD": "3"}, "build-uncached", "x")
    assert done.returncode == 3


def test_build_passes_flake_attributes(env: dict[str, str]) -> None:
    done = ci(env, "build", "nixosConfigurations.x")
    assert done.returncode == 0
    done = ci(env, "build")
    assert done.returncode == 0


def test_deploy_spec_agents_and_cache_failure(env: dict[str, str]) -> None:
    done = ci(env, "deploy-spec")
    assert done.returncode == 1
    assert "deploy-spec: not in the binary cache" in done.stderr

    cached = [
        dict(t, out="/nix/store/eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee-x") for t in TARGETS
    ]
    _ = Path(env["MOCK_TARGETS"]).write_text(json.dumps(cached), encoding="utf-8")
    done = ci(env, "deploy-spec")
    assert done.returncode == 0
    spec = cast("object", json.loads(done.stdout))
    assert spec == {
        "agents": {
            t["name"]: "/nix/store/eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee-x" for t in TARGETS
        }
    }


def test_snap_and_probe_empty_tree(env: dict[str, str], tmp_path: Path) -> None:
    done = ci(env, "snap", str(tmp_path), "nixos")
    assert done.returncode == 0
    assert "nixos.solna /nix/store/aaaa" in done.stdout
    done = ci(env, "snap", str(tmp_path), "darwin")
    assert "darwin.air" in done.stdout


def init_repo(path: Path) -> None:
    """Create a real git repository with one commit at path."""
    env = dict(os.environ)
    for args in (
        ["init", "-q"],
        ["-C", str(path), "add", "-A"],
    ):
        _ = subprocess.run(  # noqa: S603 - fixed git argv
            ["git", *args],  # noqa: S607 - git from PATH
            check=True,
            capture_output=True,
            cwd=path,
            env=env,
        )
    _ = subprocess.run(  # noqa: S603 - fixed git invocation
        [  # noqa: S607 - git from PATH
            "git",
            "-C",
            str(path),
            "-c",
            "user.email=t@t",
            "-c",
            "user.name=t",
            "commit",
            "-qm",
            "init",
        ],
        check=True,
        capture_output=True,
    )


def test_drvdiff_worktree_lifecycle(env: dict[str, str], tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _ = (repo / "f").write_text("x", encoding="utf-8")
    init_repo(repo)
    _ = Path(env["MOCK_TARGETS"]).write_text("[]", encoding="utf-8")
    bin_dir = Path(env["PATH"].split(os.pathsep)[0])
    write_mock(bin_dir, "nix-eval-jobs", "exit 0\n")

    def drvdiff(cwd: Path) -> subprocess.CompletedProcess[str]:
        return subprocess.run(  # noqa: S603 - fixed interpreter and script
            [sys.executable, str(SCRIPT), "drvdiff", "HEAD"],
            check=False,
            capture_output=True,
            text=True,
            env=env,
            cwd=cwd,
        )

    done = drvdiff(repo)
    assert done.returncode == 0, done.stderr
    assert not done.stdout
    listing = subprocess.run(  # noqa: S603 - fixed git invocation
        ["git", "-C", str(repo), "worktree", "list", "--porcelain"],  # noqa: S607 - git from PATH
        check=True,
        capture_output=True,
        text=True,
    )
    assert listing.stdout.count("worktree ") == 1


def test_report_runs_drvchanges(env: dict[str, str], tmp_path: Path) -> None:
    _ = Path(env["MOCK_TARGETS"]).write_text("[]", encoding="utf-8")
    repo = tmp_path / "repo"
    repo.mkdir()
    _ = (repo / "f").write_text("x", encoding="utf-8")
    init_repo(repo)
    done = subprocess.run(  # noqa: S603 - fixed interpreter and script
        [sys.executable, str(SCRIPT), "report", "HEAD"],
        check=False,
        capture_output=True,
        text=True,
        env=env,
        cwd=repo,
    )
    assert done.returncode == 0, done.stderr
    assert not done.stdout


def test_report_fingerprint_eval_failure(env: dict[str, str], tmp_path: Path) -> None:
    bin_dir = Path(env["PATH"].split(os.pathsep)[0])
    write_mock(bin_dir, "nix", 'case "$*" in *fingerprint*) exit 1;; esac\nexit 0\n')
    repo = tmp_path / "repo"
    repo.mkdir()
    _ = (repo / "f").write_text("x", encoding="utf-8")
    init_repo(repo)
    done = subprocess.run(  # noqa: S603 - fixed interpreter and script
        [sys.executable, str(SCRIPT), "report", "HEAD"],
        check=False,
        capture_output=True,
        text=True,
        env=env,
        cwd=repo,
    )
    assert done.returncode == 1


def test_check_linux_and_darwin_sequences(env: dict[str, str]) -> None:
    log_bin = Path(env["PATH"].split(os.pathsep)[0])
    write_mock(
        log_bin,
        "nix",
        (
            'printf \'%s\\n\' "$*" >>"${MOCK_LOG}"\n'
            'case "$*" in\n*targets.nix*) printf "[]";;\n'
            '*attrNames*) printf \'["python","style"]\';;\nesac\nexit 0\n'
        ),
    )
    done = ci(env, "check")
    assert done.returncode == 0, done.stderr
    log = Path(env["MOCK_LOG"]).read_text(encoding="utf-8")
    assert "flake-checker" in log
    assert "flake check" in log
    assert "vars check" in log
    assert "path:.#checks.x86_64-linux.python" in log


def test_check_runs_only_the_named_part(env: dict[str, str]) -> None:
    done = ci(env, "check", "hosts")
    assert done.returncode == 0, done.stderr
    log = Path(env["MOCK_LOG"]).read_text(encoding="utf-8")
    assert log.count("targets.nix") == 1
    assert len(log.splitlines()) == 1

    done = ci(env, "check", "bogus")
    assert done.returncode == 2
    assert "unknown check: bogus" in done.stderr


def test_ci_workflow_runs_every_check_part() -> None:
    from conftest import (  # noqa: PLC0415 - pytest root fixture helpers
        is_dict,
        load_module,
        yaml_dict,
    )

    root = SCRIPT.parents[2]
    text = (root / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    value: object = yaml_dict(text)
    for key in ("jobs", "check-parts", "strategy", "matrix"):
        assert is_dict(value)
        value = value[key]
    checks = cast("dict[str, object]", load_module("ci_parts", SCRIPT).CHECKS)
    assert value == {"part": list(checks)}


def test_wsl_image_size_limits(env: dict[str, str], tmp_path: Path) -> None:
    bin_dir = Path(env["PATH"].split(os.pathsep)[0])
    out = tmp_path / "m.wsl"
    write_mock(
        bin_dir,
        "sudo",
        f'if [ "$1" = "chown" ]; then exit 0; fi\ntouch "{out}"\nexit 0\n',
    )
    monkey_cwd = tmp_path
    done = subprocess.run(  # noqa: S603 - fixed interpreter and script
        [sys.executable, str(SCRIPT), "wsl-image", "accra", str(out)],
        check=False,
        capture_output=True,
        text=True,
        env=env,
        cwd=monkey_cwd,
    )
    assert done.returncode == 0, done.stderr
    assert f"{out}: 0 bytes" in done.stdout

    write_mock(
        bin_dir,
        "sudo",
        (
            'if [ "$1" = "chown" ]; then exit 0; fi\n'
            f'dd if=/dev/zero of="{out}" bs=1 count=1 2>/dev/null\n'
            f'truncate -s 2147483648 "{out}" 2>/dev/null'
            ' || perl -e \'open(F,">>","X"); truncate(F, 2147483648)\'\n'
            "exit 0\n"
        ),
    )
    done = subprocess.run(  # noqa: S603 - fixed interpreter and script
        [sys.executable, str(SCRIPT), "wsl-image", "accra", str(out)],
        check=False,
        capture_output=True,
        text=True,
        env=env,
        cwd=monkey_cwd,
    )
    assert done.returncode == 1
    assert "exceeds the 2 GiB" in done.stderr


def test_admins_reconciles_keys(env: dict[str, str], tmp_path: Path) -> None:
    bin_dir = Path(env["PATH"].split(os.pathsep)[0])
    write_mock(bin_dir, "clan", 'printf \'%s\\n\' "$*" >>"${MOCK_CLAN_LOG}"\nexit 0\n')
    real_git = shutil.which("git")
    assert real_git is not None
    write_mock(
        bin_dir,
        "git",
        'if [ "$1" = "rev-parse" ]; then pwd; exit 0; fi\nexec "'
        + real_git
        + '" "$@"\n',
    )
    write_mock(
        bin_dir,
        "nix",
        'printf \'{"user":"annt","keys":["age1new"]}\'\nexit 0\n',
    )
    env["MOCK_CLAN_LOG"] = str(tmp_path / "clan.log")
    repo = tmp_path / "repo"
    key_dir = repo / "sops/users/annt"
    key_dir.mkdir(parents=True)
    _ = (key_dir / "key.json").write_text(
        json.dumps([{"publickey": "age1old"}]), encoding="utf-8"
    )
    done = subprocess.run(  # noqa: S603 - fixed interpreter and script
        [sys.executable, str(SCRIPT), "admins"],
        check=False,
        capture_output=True,
        text=True,
        env=env,
        cwd=repo,
    )
    assert done.returncode == 0, done.stderr
    log = Path(env["MOCK_CLAN_LOG"]).read_text(encoding="utf-8")
    assert "secrets users add-key annt --age-key age1new" in log
    assert "secrets users remove-key annt --age-key age1old" in log
    assert "vars fix" in log


def test_failing_command_exits_with_its_status(env: dict[str, str]) -> None:
    bin_dir = Path(env["PATH"].split(os.pathsep)[0])
    write_mock(bin_dir, "nix", "exit 7\n")
    done = ci(env, "build", "x")
    assert done.returncode == 7


def test_probe_without_nix_eval_jobs_falls_back_to_nix_run(
    env: dict[str, str], tmp_path: Path
) -> None:
    tree = tmp_path / "tree"
    tree.mkdir()
    done = subprocess.run(  # noqa: S603 - fixed interpreter and script
        [sys.executable, str(SCRIPT), "probe", str(tree)],
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )
    assert done.returncode == 0
    log = Path(env["MOCK_LOG"]).read_text(encoding="utf-8")
    assert "probes.nix" in log


def test_probe_skips_empty_and_neither_lines(
    env: dict[str, str], tmp_path: Path
) -> None:
    bin_dir = Path(env["PATH"].split(os.pathsep)[0])
    write_mock(
        bin_dir,
        "nix-eval-jobs",
        (
            "printf '\\n%s\\n%s\\n' "
            '\'{"attr":"x","note":"neither"}\' '
            '\'{"attr":"y","drvPath":"/nix/store/y.drv"}\'\n'
        ),
    )
    tree = tmp_path / "tree"
    tree.mkdir()
    done = subprocess.run(  # noqa: S603 - fixed interpreter and script
        [sys.executable, str(SCRIPT), "probe", str(tree)],
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )
    assert done.returncode == 0
    assert done.stdout == "probe.y /nix/store/y.drv\n"


def test_uncached_skips_blank_lines(env: dict[str, str]) -> None:
    done = ci(env, "uncached", stdin="\n\n")
    assert done.returncode == 0
    assert not done.stdout


def check_with_platform(
    monkeypatch: pytest.MonkeyPatch, system: str
) -> list[list[str]]:
    """Run cmd_check with every command recorded and a faked platform.

    Returns:
        The command argument lists.
    """
    from conftest import load_module  # noqa: PLC0415 - pytest root fixture helpers

    ci = load_module(f"ci_check_{system}", SCRIPT)
    calls: list[list[str]] = []

    def record(cmd: list[str], **_kw: object) -> None:
        calls.append(list(cmd))

    def names(cmd: list[str]) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(cmd, 0, '["python","style"]', "")

    monkeypatch.setattr(ci, "run", record)
    monkeypatch.setattr(ci, "capture", names)
    monkeypatch.setattr("platform.system", lambda: system)

    def no_rows(_tree: object, _kinds: object) -> str:
        return ""

    monkeypatch.setattr(ci, "snapshot_rows", no_rows)
    check = cast("Callable[[list[str]], int]", cast("object", ci.cmd_check))
    assert check([]) == 0
    return calls


def test_check_darwin_builds_python_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = check_with_platform(monkeypatch, "Darwin")
    assert all("--all-systems" not in cmd for cmd in calls)
    assert any("path:.#checks.x86_64-linux.python" in cmd for cmd in calls)
    assert any("flake-checker" in x for cmd in calls for x in cmd)


def test_check_linux_all_systems(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = check_with_platform(monkeypatch, "Linux")
    assert any("--all-systems" in cmd for cmd in calls)
    built = [cmd for cmd in calls if "path:.#checks.x86_64-linux.style" in cmd]
    assert len(built) == 1
    assert "path:.#checks.x86_64-linux.python" not in built[0]


def test_run_failure_exits_and_capture_failure_writes_stderr() -> None:
    from conftest import load_module  # noqa: PLC0415 - pytest root fixture helpers

    ci = load_module("ci_run_fail", SCRIPT)
    run_fn = cast("Callable[[list[str]], None]", cast("object", ci.run))
    capture_fn = cast("Callable[[list[str]], object]", cast("object", ci.capture))
    with pytest.raises(SystemExit) as err:
        run_fn(["sh", "-c", "exit 5"])
    assert err.value.code == 5
    with pytest.raises(SystemExit) as err:
        _ = capture_fn(["sh", "-c", "echo out-err >&2; exit 6"])
    assert err.value.code == 6


def test_worktree_signal_handler_removes_and_reraises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import signal as sig  # noqa: PLC0415 - signal numbers for the fake kill

    import conftest  # noqa: PLC0415 - pytest root fixture helpers

    ci = conftest.load_module("ci_signal", SCRIPT)
    monkeypatch.chdir(tmp_path)
    repo = tmp_path / "repo"
    repo.mkdir()
    _ = (repo / "f").write_text("x", encoding="utf-8")
    init_repo(repo)
    monkeypatch.chdir(repo)
    killed: list[int] = []
    delivered: list[int] = []
    real_kill = os.kill

    def fake_kill(_pid: int, signum: int) -> None:
        killed.append(signum)  # the handler's re-raise, swallowed here

    def deliver(pid: int, signum: int) -> None:
        delivered.append(signum)
        monkeypatch.setattr(os, "kill", fake_kill)
        real_kill(pid, signum)

    monkeypatch.setattr(os, "kill", deliver)
    tmp = tmp_path / "wt"
    tmp.mkdir()
    worktree = cast(
        "Callable[[Path, str], AbstractContextManager[Path]]",
        cast("object", ci.base_worktree),
    )
    with worktree(tmp, "HEAD"):
        os.kill(os.getpid(), sig.SIGINT)
    assert sig.SIGINT in killed
    assert not (tmp / "base").exists()


def test_admins_noop_when_keys_match(env: dict[str, str], tmp_path: Path) -> None:
    bin_dir = Path(env["PATH"].split(os.pathsep)[0])
    write_mock(bin_dir, "clan", 'printf \'%s\\n\' "$*" >>"${MOCK_CLAN_LOG}"\nexit 0\n')
    real_git = shutil.which("git")
    assert real_git is not None
    write_mock(
        bin_dir,
        "git",
        'if [ "$1" = "rev-parse" ]; then pwd; exit 0; fi\nexec "'
        + real_git
        + '" "$@"\n',
    )
    write_mock(
        bin_dir,
        "nix",
        'printf \'{"user":"annt","keys":["age1same"]}\'\nexit 0\n',
    )
    env["MOCK_CLAN_LOG"] = str(tmp_path / "clan.log")
    repo = tmp_path / "repo"
    key_dir = repo / "sops/users/annt"
    key_dir.mkdir(parents=True)
    _ = (key_dir / "key.json").write_text(
        json.dumps([{"publickey": "age1same"}]), encoding="utf-8"
    )
    done = subprocess.run(  # noqa: S603 - fixed interpreter and script
        [sys.executable, str(SCRIPT), "admins"],
        check=False,
        capture_output=True,
        text=True,
        env=env,
        cwd=repo,
    )
    assert done.returncode == 0, done.stderr
    log = Path(env["MOCK_CLAN_LOG"]).read_text(encoding="utf-8")
    assert "add-key" not in log
    assert "remove-key" not in log
    assert "vars fix" in log
