"""Run every maintenance task in name order; one failure never stops the rest.

The task table comes from ``MAINTENANCE_TASKS``: a JSON object mapping each
task name to its argv. The job exits 1 when any task failed or could not
start, so ``just jobs list --failed`` shows it.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from typing import cast

type Tasks = dict[str, list[str]]


def say(message: str, *, error: bool = False) -> None:
    """Write one line to the job log."""
    print(
        f"maintenance: {message}", file=sys.stderr if error else sys.stdout, flush=True
    )


def run_task(name: str, argv: list[str]) -> bool:
    """Run one task with inherited output.

    Returns:
        True when it exited zero.
    """
    say(f"[{name}] running...")
    try:
        code = subprocess.run(argv, check=False).returncode  # noqa: S603 - argv from the Nix task table
    except OSError as err:
        say(f"[{name}] failed to start: {err.strerror or err}", error=True)
        return False
    if code == 0:
        say(f"[{name}] ok")
        return True
    say(f"[{name}] failed (exit {code})", error=True)
    return False


def main() -> int:
    """Run the configured tasks.

    Returns:
        Zero when every task succeeded, one otherwise.
    """
    tasks = cast("Tasks", json.loads(os.environ["MAINTENANCE_TASKS"]))
    results = [run_task(name, tasks[name]) for name in sorted(tasks)]
    return 0 if all(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
