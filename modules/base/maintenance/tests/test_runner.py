"""Behavior of the maintenance runner, through its real entry point."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from conftest import shell_script

SCRIPT = Path(__file__).parents[1] / "runner.py"


def run(tasks: dict[str, list[str]]) -> subprocess.CompletedProcess[str]:
    """Run the runner with a task table.

    Returns:
        The completed process.
    """
    return subprocess.run(  # noqa: S603 - fixed interpreter and script
        [sys.executable, str(SCRIPT)],
        capture_output=True,
        text=True,
        check=False,
        env=os.environ | {"MAINTENANCE_TASKS": json.dumps(tasks)},
    )


def test_all_tasks_run_in_name_order_and_succeed(tmp_path: Path) -> None:
    ok = shell_script(tmp_path / "ok", 'echo "ran $1"')
    done = run({"zeta": [str(ok), "z"], "alpha": [str(ok), "a"]})
    assert done.returncode == 0
    assert done.stdout.splitlines() == [
        "maintenance: [alpha] running...",
        "ran a",
        "maintenance: [alpha] ok",
        "maintenance: [zeta] running...",
        "ran z",
        "maintenance: [zeta] ok",
    ]
    assert not done.stderr


def test_a_failing_task_fails_the_job_but_the_rest_still_run(tmp_path: Path) -> None:
    ok = shell_script(tmp_path / "ok", 'touch "$1"')
    bad = shell_script(tmp_path / "bad", "exit 3")
    marker = tmp_path / "marker"
    done = run({"a-bad": [str(bad)], "b-after": [str(ok), str(marker)]})
    assert done.returncode == 1
    assert "maintenance: [a-bad] failed (exit 3)" in done.stderr
    assert marker.exists()
    assert "maintenance: [b-after] ok" in done.stdout


def test_a_task_that_cannot_start_is_a_failure(tmp_path: Path) -> None:
    done = run({"gone": [str(tmp_path / "missing")]})
    assert done.returncode == 1
    assert "maintenance: [gone] failed to start" in done.stderr


def test_no_tasks_succeeds() -> None:
    done = run({})
    assert done.returncode == 0
    assert not done.stdout
