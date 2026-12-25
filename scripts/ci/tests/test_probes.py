"""Port of tests/ci/probes.sh: probe sharding against a fake nix-eval-jobs."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / "ci.py"

MOCK = """\
workers=
memory=
expr=
while [ "$#" -gt 0 ]; do
    case "$1" in
        --workers)
            workers="$2"
            shift 2
            ;;
        --max-memory-size)
            memory="$2"
            shift 2
            ;;
        --expr)
            expr="$2"
            shift 2
            ;;
        *)
            shift
            ;;
    esac
done

printf 'call\\n' >>"${MOCK_CALLS}"
printf 'workers=%s\\nmemory=%s\\nexpr=%s\\n' "${workers}" "${memory}" \\
    "${expr}" >>"${MOCK_LOG}"

if [ "${MOCK_MODE:-}" = evaluator-failure ]; then
    exit 23
fi

emit_nixos() {
    printf '%s\\n' \\
        '{"attr":"nixos-probe.alpha","drvPath":"/nix/store/nixos-alpha.drv"}' \\
        '{"attr":"nixos-probe.omega","drvPath":"/nix/store/nixos-omega.drv"}'
}

emit_darwin() {
    printf '%s\\n' \\
        '{"attr":"darwin-probe.beta","drvPath":"/nix/store/darwin-beta.drv"}' \\
        '{"attr":"darwin-probe.delta","drvPath":"/nix/store/darwin-delta.drv"}'
}

emit_home() {
    if [ "${MOCK_MODE:-}" = missing-expected-error ]; then
        printf '%s\\n' \\
            '{"attr":"home-probe.whatsapp","drvPath":"/nix/store/home-whatsapp.drv"}'
    else
        printf '%s\\n' '{"attr":"home-probe.whatsapp","error":"expected home error"}'
    fi
    printf '%s\\n' '{"attr":"home-probe.zulu","drvPath":"/nix/store/home-zulu.drv"}'
    if [ "${MOCK_MODE:-}" = unexpected-error ]; then
        printf '%s\\n' '{"attr":"home-probe.unexpected","error":"unexpected error"}'
    fi
}

emit_home_darwin() {
    printf '%s\\n' \\
        '{"attr":"home-darwin-probe.chromium","error":"expected darwin home error"}' \\
        '{"attr":"home-darwin-probe.xterm","drvPath":"/nix/store/home-darwin-xterm.drv"}'
}

case "${expr}" in
    *home-darwin-probe*) emit_home_darwin ;;
    *home-probe*) emit_home ;;
    *darwin-probe*) emit_darwin ;;
    *nixos-probe*) emit_nixos ;;
    *)
        emit_nixos
        emit_darwin
        emit_home
        emit_home_darwin
        ;;
esac
"""

EXPECTED_ALL = """\
probe.darwin-probe.beta /nix/store/darwin-beta.drv
probe.darwin-probe.delta /nix/store/darwin-delta.drv
probe.home-darwin-probe.chromium eval-error
probe.home-darwin-probe.xterm /nix/store/home-darwin-xterm.drv
probe.home-probe.whatsapp eval-error
probe.home-probe.zulu /nix/store/home-zulu.drv
probe.nixos-probe.alpha /nix/store/nixos-alpha.drv
probe.nixos-probe.omega /nix/store/nixos-omega.drv
"""
EXPECTED_NIXOS = """\
probe.nixos-probe.alpha /nix/store/nixos-alpha.drv
probe.nixos-probe.omega /nix/store/nixos-omega.drv
"""
EXPECTED_DARWIN = """\
probe.darwin-probe.beta /nix/store/darwin-beta.drv
probe.darwin-probe.delta /nix/store/darwin-delta.drv
"""
EXPECTED_HOME = """\
probe.home-probe.whatsapp eval-error
probe.home-probe.zulu /nix/store/home-zulu.drv
"""
EXPECTED_HOME_DARWIN = """\
probe.home-darwin-probe.chromium eval-error
probe.home-darwin-probe.xterm /nix/store/home-darwin-xterm.drv
"""


@pytest.fixture
def probes_env(tmp_path: Path) -> dict[str, str]:
    """Build a fake nix-eval-jobs on PATH and the probe fixture tree.

    Returns:
        The environment for one probe invocation.
    """
    import conftest  # noqa: PLC0415 - pytest root fixture helpers

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _ = conftest.shell_script(bin_dir / "nix-eval-jobs", MOCK)
    root = tmp_path / "tree"
    (root / "tests").mkdir(parents=True)
    _ = (root / "tests/probe-errors.txt").write_text(
        "probe.home-darwin-probe.chromium\nprobe.home-probe.whatsapp\n",
        encoding="utf-8",
    )
    env = dict(os.environ)
    env["PATH"] = f"{bin_dir}{os.pathsep}{env['PATH']}"
    env["MOCK_LOG"] = str(tmp_path / "mock.log")
    env["MOCK_CALLS"] = str(tmp_path / "mock.calls")
    env["MOCK_MODE"] = ""
    Path(env["MOCK_LOG"]).touch()
    Path(env["MOCK_CALLS"]).touch()
    _ = env.pop("PROBE_WORKERS", None)
    _ = env.pop("PROBE_MAX_MEMORY", None)
    return env


def probe(
    env: dict[str, str], root: Path, target: str = ""
) -> subprocess.CompletedProcess[str]:
    """Run `ci.py probe` against the fixture tree.

    Returns:
        The completed process.
    """
    return subprocess.run(  # noqa: S603 - fixed interpreter and script
        [sys.executable, str(SCRIPT), "probe", str(root), target],
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )


def check_probes(
    env: dict[str, str], root: Path, target: str = ""
) -> subprocess.CompletedProcess[str]:
    """Run `ci.py probes` against the fixture tree.

    Returns:
        The completed process.
    """
    return subprocess.run(  # noqa: S603 - fixed interpreter and script
        [sys.executable, str(SCRIPT), "probes", str(root), target],
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )


def fixture_root(env: dict[str, str]) -> Path:
    """Locate the probe fixture tree of an environment.

    Returns:
        Its path.
    """
    return Path(env["MOCK_LOG"]).parent / "tree"


def test_defaults_and_target_matrix(probes_env: dict[str, str]) -> None:
    root = fixture_root(probes_env)

    done = probe(probes_env, root)
    assert done.returncode == 0
    assert done.stdout == EXPECTED_ALL
    log = Path(probes_env["MOCK_LOG"]).read_text(encoding="utf-8")
    cores = os.cpu_count() or 1
    memory = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    assert f"workers={max(1, min(cores, memory // 2 // 2048 // 1024**2))}\n" in log
    assert "memory=2048\n" in log

    probes_env["PROBE_WORKERS"] = "7"
    probes_env["PROBE_MAX_MEMORY"] = "1234"

    assert probe(probes_env, root).stdout == EXPECTED_ALL
    assert probe(probes_env, root, "").stdout == EXPECTED_ALL

    nixos = probe(probes_env, root, "nixos-probe").stdout
    darwin = probe(probes_env, root, "darwin-probe").stdout
    home = probe(probes_env, root, "home-probe").stdout
    home_darwin = probe(probes_env, root, "home-darwin-probe").stdout
    assert nixos == EXPECTED_NIXOS
    assert darwin == EXPECTED_DARWIN
    assert home == EXPECTED_HOME
    assert home_darwin == EXPECTED_HOME_DARWIN
    concatenated = "".join(
        sorted((nixos + darwin + home + home_darwin).splitlines(keepends=True))
    )
    assert concatenated == EXPECTED_ALL
    assert probe(probes_env, root).stdout == concatenated
    log = Path(probes_env["MOCK_LOG"]).read_text(encoding="utf-8")
    assert "workers=7\n" in log
    assert "memory=1234\n" in log


def test_shard_selection_and_acceptance(probes_env: dict[str, str]) -> None:
    root = fixture_root(probes_env)
    for target in ("nixos-probe", "darwin-probe", "home-probe", "home-darwin-probe"):
        for part in (0, 1):
            done = check_probes(probes_env, root, f"{target}/{part}/2")
            assert done.returncode == 0
            log = Path(probes_env["MOCK_LOG"]).read_text(encoding="utf-8")
            assert f'target = "{target}"; part = {part}; parts = 2;' in log

    assert check_probes(probes_env, root, "home-probe").returncode == 0
    assert check_probes(probes_env, root, "home-darwin-probe").returncode == 0
    assert check_probes(probes_env, root).returncode == 0


def test_unexpected_and_missing_errors_fail(probes_env: dict[str, str]) -> None:
    root = fixture_root(probes_env)
    probes_env["MOCK_MODE"] = "unexpected-error"
    assert check_probes(probes_env, root, "home-probe").returncode != 0

    probes_env["MOCK_MODE"] = "missing-expected-error"
    assert check_probes(probes_env, root, "home-probe").returncode != 0


def test_evaluator_failure_propagates_status(probes_env: dict[str, str]) -> None:
    root = fixture_root(probes_env)
    probes_env["MOCK_MODE"] = "evaluator-failure"
    done = check_probes(probes_env, root, "home-probe")
    assert done.returncode == 23


@pytest.mark.parametrize(
    ("command", "target"),
    [
        ("probe", "nixos-probe; touch /tmp/probe-target-accepted"),
        ("probes", "nixos-probe; touch /tmp/probe-target-accepted"),
        ("probes", "home-probe/2/2"),
        ("probes", "nixos-probe/0"),
    ],
)
def test_invalid_target_never_reaches_eval_jobs(
    probes_env: dict[str, str], command: str, target: str
) -> None:
    root = fixture_root(probes_env)
    before = Path(probes_env["MOCK_CALLS"]).read_text(encoding="utf-8")
    runner = probe if command == "probe" else check_probes
    done = runner(probes_env, root, target)
    assert done.returncode == 2
    assert f"unknown probe target: {target}" in done.stderr
    after = Path(probes_env["MOCK_CALLS"]).read_text(encoding="utf-8")
    assert before == after
