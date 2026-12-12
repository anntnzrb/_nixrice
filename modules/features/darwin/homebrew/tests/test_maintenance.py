"""Behavior of maintenance.py driven as a subprocess with a fake brew."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from conftest import shell_script

SCRIPT = Path(__file__).parents[1] / "maintenance.py"
LIB = Path(__file__).parents[5] / "lib"

CASKS = "aerospace\nbrave-browser\nfirefox\n"
FORMULAE = "git\njq\n"


def write_brew(tmp_path: Path, behavior: str) -> Path:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    return shell_script(bin_dir / "brew", behavior)


def run_maintenance(
    tmp_path: Path, brew: Path, casks: str = CASKS, formulae: str = FORMULAE
) -> subprocess.CompletedProcess[str]:
    declared_casks = tmp_path / "declared-casks"
    declared_formulae = tmp_path / "declared-formulae"
    _ = declared_casks.write_text(casks, encoding="utf-8")
    _ = declared_formulae.write_text(formulae, encoding="utf-8")
    return subprocess.run(  # noqa: S603 - the script under test, no shell
        [sys.executable, str(SCRIPT)],
        env={
            **os.environ,
            "BREW": str(brew),
            "DECLARED_CASKS": str(declared_casks),
            "DECLARED_FORMULAE": str(declared_formulae),
            "PATH": os.environ["PATH"],
            "PYTHONPATH": str(LIB),
        },
        capture_output=True,
        text=True,
        check=False,
    )


def test_reports_only_undeclared_sorted_unique(tmp_path: Path) -> None:
    script = (
        'case "$1" in\n'
        "  list) printf 'firefox\\nzzz\\nvlc\\nzzz\\n';;\n"
        "  leaves) printf 'git\\nwget\\n';;\n"
        "esac"
    )
    brew = write_brew(tmp_path, script)
    done = run_maintenance(tmp_path, brew)
    assert done.returncode == 0, done.stderr
    expected = (
        "brew: casks installed outside rice:\n"
        "  vlc\n"
        "  zzz\n"
        "brew: formulae installed outside rice:\n"
        "  wget\n"
    )
    assert done.stdout == expected


def test_quiet_when_nothing_undeclared(tmp_path: Path) -> None:
    script = (
        'case "$1" in\n'
        "  list) printf 'firefox\\n';;\n"
        "  leaves) printf 'git\\n';;\n"
        "esac"
    )
    brew = write_brew(tmp_path, script)
    done = run_maintenance(tmp_path, brew)
    assert done.returncode == 0, done.stderr
    assert not done.stdout


def test_step_failure_sets_status_but_continues(tmp_path: Path) -> None:
    script = (
        'printf \'%s\\n\' "$1" >> "$BREW_STEPS"\n'
        'if [ "$1" = upgrade ]; then echo "upgrade denied" >&2; exit 7; fi\n'
        'case "$1" in\n'
        "  list) printf 'firefox\\n';;\n"
        "  leaves) printf 'git\\n';;\n"
        "esac"
    )
    brew = write_brew(tmp_path, script)
    steps = tmp_path / "steps"
    env_steps = dict(os.environ, BREW_STEPS=str(steps))
    declared_casks = tmp_path / "dc"
    declared_formulae = tmp_path / "df"
    _ = declared_casks.write_text(CASKS, encoding="utf-8")
    _ = declared_formulae.write_text(FORMULAE, encoding="utf-8")
    done = subprocess.run(  # noqa: S603 - the script under test, no shell
        [sys.executable, str(SCRIPT)],
        env={
            **env_steps,
            "BREW": str(brew),
            "DECLARED_CASKS": str(declared_casks),
            "DECLARED_FORMULAE": str(declared_formulae),
            "PYTHONPATH": str(LIB),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 1
    assert done.stderr == "brew: upgrade failed (exit 7)\nupgrade denied\n"
    assert steps.read_text(encoding="utf-8").splitlines() == [
        "update",
        "upgrade",
        "cleanup",
        "list",
        "leaves",
    ]


def test_listing_failure_sets_status(tmp_path: Path) -> None:
    script = 'case "$1" in\n  list) exit 1;;\n  leaves) exit 1;;\nesac'
    brew = write_brew(tmp_path, script)
    done = run_maintenance(tmp_path, brew)
    assert done.returncode == 1
    assert done.stderr.splitlines() == [
        "brew: list failed (exit 1)",
        "brew: leaves failed (exit 1)",
    ]
    assert not done.stdout
