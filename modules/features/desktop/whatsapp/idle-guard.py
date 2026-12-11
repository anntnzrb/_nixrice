"""Quit WhatsApp while it holds a sleep assertion and the user is idle."""

from __future__ import annotations

import argparse
import contextlib
import os
import re
import signal
import subprocess
import time
from datetime import datetime

PGREP = "/usr/bin/pgrep"
PMSET = "/usr/bin/pmset"
IOREG = "/usr/sbin/ioreg"
LID_CLOSED_THRESHOLD = 60
SLEEP_TYPES = ("PreventUserIdleSystemSleep", "PreventSystemSleep")


class Args(argparse.Namespace):
    """Parsed command line."""

    app_path: str = ""
    sleep_block_seconds: int = 0
    kill_grace_seconds: int = 0


def log(message: str) -> None:
    """Report one line to the service log with a local-time stamp."""
    stamp = datetime.now().astimezone().strftime("%Y-%m-%dT%H:%M:%S%z")
    print(f"{stamp} {message}", flush=True)


def pause(seconds: float) -> None:
    """Wait between SIGTERM and SIGKILL; tests replace this to stay fast."""
    time.sleep(seconds)


def capture(*args: str) -> str:
    """Run a command, returning its stdout however it exits.

    Returns:
        The standard output; exit status and stderr are ignored.
    """
    result = subprocess.run(  # noqa: S603 - fixed argv
        [*args],
        capture_output=True,
        text=True,
        check=False,
    )
    return result.stdout


def awk_int(text: str) -> int:
    """Read a number the way awk's unary plus does: leading digits or zero.

    Returns:
        The leading decimal digits as an integer, or zero.
    """
    match = re.match(r"\d+", text)
    return int(match.group()) if match else 0


def field(fields: list[str], index: int) -> str:
    """Read a whitespace field the way awk does: missing fields are empty.

    Returns:
        The field at ``index``, or an empty string.
    """
    return fields[index] if index < len(fields) else ""


def whatsapp_pids(app_path: str) -> list[int]:
    """List pids of processes running from inside the app bundle.

    Returns:
        The matching process ids.
    """
    output = capture(PGREP, "-f", f"^{app_path}/Contents/")
    return [int(token) for token in output.split()]


def in_call(assertions: str, ours: set[int]) -> bool:
    """Whether coreaudiod holds an assertion created for one of our pids.

    Returns:
        Whether a call is in progress.
    """
    owner = ""
    for line in assertions.splitlines():
        fields = line.split()
        if not fields:
            continue
        if field(fields, 0) == "pid":
            owner = field(fields, 1)
        elif field(fields, 0) == "Created":
            created = (
                field(fields, 1) == "for"
                and field(fields, 2) == "PID:"
                and awk_int(field(fields, 3)) in ours
            )
            if created and re.match(r"\d+\(coreaudiod\)", owner):
                return True
    return False


def hid_idle_seconds() -> int:
    """Read the HID idle time in whole seconds, zero when unknown.

    Returns:
        Seconds since the last human input.
    """
    for line in capture(IOREG, "-c", "IOHIDSystem").splitlines():
        if "HIDIdleTime" in line:
            return int(int(line.split()[-1]) / 1_000_000_000)
    return 0


def lid_closed() -> bool:
    """Whether the laptop lid is closed.

    Returns:
        Whether AppleClamshellState is Yes.
    """
    output = capture(IOREG, "-r", "-k", "AppleClamshellState", "-d1")
    for line in output.splitlines():
        if '"AppleClamshellState"' in line:
            return line.split()[-1] == "Yes"
    return False


def find_blocker(assertions: str, ours: set[int], minimum: int) -> str | None:
    """Find the first long-held sleep assertion attributable to our pids.

    Returns:
        ``TYPE "NAME"`` of the blocking assertion, or None.
    """
    hit = False
    camera = False
    assertion_type = ""
    name = ""
    for line in assertions.splitlines():
        fields = line.split()
        if not fields:
            continue
        if fields[0] == "pid":
            if hit:
                return f'{assertion_type} "{name}"'
            assertion_type = fields[4]
            match = re.search(r'"([^"]*)"', line)
            name = match.group(1) if match else ""
            hours, minutes, seconds = (int(part) for part in fields[3].split(":"))
            duration = hours * 3600 + minutes * 60 + seconds
            blocks = duration >= minimum and assertion_type in SLEEP_TYPES
            hit = blocks and awk_int(fields[1]) in ours
            camera = blocks and name.startswith("cameracaptured")
        elif camera and field(fields, 0) == "Created":
            hit = hit or (
                field(fields, 2) == "PID:" and awk_int(field(fields, 3)) in ours
            )
    if hit:
        return f'{assertion_type} "{name}"'
    return None


def main(argv: list[str] | None = None) -> int:
    """Run the guard once.

    Returns:
        The process exit status.
    """
    parser = argparse.ArgumentParser(
        description="Quit WhatsApp while it blocks sleep.",
    )
    _ = parser.add_argument("app_path")
    _ = parser.add_argument("sleep_block_seconds", type=int)
    _ = parser.add_argument("kill_grace_seconds", type=int)
    args = parser.parse_args(argv, namespace=Args())

    pids = whatsapp_pids(args.app_path)
    if not pids:
        return 0
    pid_list = "".join(f"{pid} " for pid in pids)

    assertions = capture(PMSET, "-g", "assertions")
    if in_call(assertions, set(pids)):
        return 0

    idle = hid_idle_seconds()
    threshold = args.sleep_block_seconds
    if lid_closed():
        threshold = LID_CLOSED_THRESHOLD
    if idle < threshold:
        return 0

    blocker = find_blocker(assertions, set(pids), threshold)
    if blocker is None:
        return 0

    for pid in pids:
        with contextlib.suppress(OSError):
            os.kill(pid, signal.SIGTERM)
    reason = f"holding {blocker} for over {threshold}s while user idle {idle}s"
    log(f"sent SIGTERM to WhatsApp pids={pid_list}: {reason}")
    pause(args.kill_grace_seconds)

    for pid in pids:
        try:
            os.kill(pid, 0)
        except OSError:
            continue
        with contextlib.suppress(OSError):
            os.kill(pid, signal.SIGKILL)
        log(f"sent SIGKILL to WhatsApp pid={pid} after {args.kill_grace_seconds}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
