"""Health of the scheduled jobs and services this repo installs on this host, JSON."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import TypedDict, cast

type Json = str | int | float | bool | list[Json] | dict[str, Json] | None

HOME_PREFIX = "org.nix-community.home."
SYSTEM_GLOB = "org.nixos.*.plist"
DAEMON_DIR = "/Library/LaunchDaemons"
TAIL = 40


class JobsError(Exception):
    """A failure the caller can act on; reported as JSON."""


class Job(TypedDict):
    """One managed job or service.

    ``pid`` is set while it runs; a running keepalive service whose last exit
    was nonzero restarted and recovered, so it is not failed.
    """

    label: str
    domain: str
    state: str | None
    pid: int | None
    runs: int | None
    lastExit: int | None
    log: str | None
    logBytes: int | None


def run(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    """Run one command.

    Returns:
        The completed process.

    Raises:
        JobsError: When the executable is missing.
    """
    try:
        return subprocess.run(  # noqa: S603 - fixed argument lists, never a shell
            cmd, check=False, capture_output=True, text=True
        )
    except FileNotFoundError as err:
        msg = f"{cmd[0]} is not on PATH"
        raise JobsError(msg) from err


def out(cmd: list[str]) -> str:
    """Run a command that must succeed.

    Returns:
        Its stdout.

    Raises:
        JobsError: When it exits non-zero.
    """
    done = run(cmd)
    if done.returncode != 0:
        msg = f"{cmd[0]} failed: {done.stderr.strip()}"
        raise JobsError(msg)
    return done.stdout


def log_size(path: str | None) -> int | None:
    """Measure a log file.

    Returns:
        Its bytes, or None when there is none or it cannot be read.
    """
    if path is None:
        return None
    try:
        return Path(path).stat().st_size
    except OSError:
        return None


def blank(label: str, domain: str) -> Job:
    """Build a job whose service manager could not be interrogated.

    Returns:
        The job, every field null.
    """
    return Job(
        label=label,
        domain=domain,
        state=None,
        pid=None,
        runs=None,
        lastExit=None,
        log=None,
        logBytes=None,
    )


def darwin_job(domain: str, label: str) -> Job:
    """Describe one launchd job; a failed print keeps the job with null fields.

    Returns:
        The job.
    """
    job = blank(label, domain)
    target = f"system/{label}" if domain == "system" else f"gui/{os.getuid()}/{label}"
    done = run(["launchctl", "print", target])
    if done.returncode != 0:
        return job
    for line in done.stdout.splitlines():
        key, sep, value = line.strip().partition(" = ")
        if not sep:
            continue
        if key == "state":
            job["state"] = value
        elif key == "runs":
            job["runs"] = int(value)
        elif key == "pid":
            job["pid"] = int(value)
        elif key == "last exit code":
            job["lastExit"] = None if value == "(never exited)" else int(value)
        elif key == "stdout path":
            job["log"] = value
    job["logBytes"] = log_size(job["log"])
    return job


def darwin_jobs() -> list[Job]:
    """Describe all managed launchd jobs.

    Returns:
        The home-manager agents and nix-darwin daemons.
    """
    jobs: list[Job] = []
    for line in out(["launchctl", "list"]).splitlines()[1:]:
        label = line.split("\t")[-1].strip()
        if label.startswith(HOME_PREFIX):
            jobs.append(darwin_job("gui", label))
    daemons = Path(os.environ.get("JOBS_DAEMON_DIR", DAEMON_DIR))
    jobs.extend(
        darwin_job("system", plist.stem) for plist in sorted(daemons.glob(SYSTEM_GLOB))
    )
    return jobs


def linux_jobs() -> list[Job]:
    """Describe managed user services.

    Returns:
        The user units whose fragment is in the user config dir.
    """
    jobs: list[Job] = []
    root = Path.home() / ".config" / "systemd" / "user"
    listing = out([
        "systemctl",
        "--user",
        "list-units",
        "--all",
        "--type=service",
        "--no-legend",
        "--plain",
    ])
    for line in listing.splitlines():
        if not line.strip():
            continue
        unit = line.split()[0]
        show = out([
            "systemctl",
            "--user",
            "show",
            unit,
            "-p",
            "FragmentPath,ActiveState,ExecMainStatus,NRestarts,MainPID",
        ])
        props: dict[str, str] = {}
        for row in show.splitlines():
            key, sep, value = row.partition("=")
            if sep:
                props[key] = value
        if not Path(props["FragmentPath"]).is_relative_to(root):
            continue
        jobs.append(
            Job(
                label=unit,
                domain="user",
                state=props["ActiveState"],
                pid=int(props["MainPID"]) or None,
                runs=int(props["NRestarts"]),
                lastExit=int(props["ExecMainStatus"]),
                log=None,
                logBytes=None,
            )
        )
    return jobs


def collect() -> list[Job]:
    """Describe every managed job on this host.

    Returns:
        The jobs.
    """
    if sys.platform == "darwin":
        return darwin_jobs()
    return linux_jobs()


def short(label: str) -> str:
    """Trim a label or unit to its trailing name.

    Returns:
        The trailing name, without any .service suffix.
    """
    return label.removesuffix(".service").rsplit(".", maxsplit=1)[-1]


def tail(job: Job) -> list[str] | None:
    """Read the last log lines of a job.

    Returns:
        The lines, or None when no log is available.
    """
    if job["domain"] == "user":
        return out([
            "journalctl",
            "--user",
            "-u",
            job["label"],
            "-n",
            str(TAIL),
            "-o",
            "cat",
        ]).splitlines()
    path = job["log"]
    if path is None:
        return None
    try:
        lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    return lines[-TAIL:]


def failed(job: Job) -> bool:
    """Tell whether a job needs attention: it is down after a nonzero exit.

    Returns:
        True when its last exit was nonzero and it is not running now.
    """
    return bool(job["lastExit"]) and job["pid"] is None


def cmd_list(*, only_failed: bool) -> dict[str, Json]:
    """List every managed job, or only the failed ones.

    Returns:
        The list report.
    """
    jobs = collect()
    if only_failed:
        jobs = [job for job in jobs if failed(job)]
    return {"jobs": [cast("Json", dict(job)) for job in jobs]}


def cmd_show(name: str) -> dict[str, Json]:
    """Describe one job, matched by label or short name, with its log tail.

    Returns:
        The job report.

    Raises:
        JobsError: When no managed job matches.
    """
    for job in collect():
        if job["label"] == name or short(job["label"]) == name:
            report = cast("dict[str, Json]", dict(job))
            report["tail"] = cast("Json", tail(job))
            return report
    msg = f"unknown job: {name}"
    raise JobsError(msg)


def parser() -> argparse.ArgumentParser:
    """Build the command-line interface.

    Returns:
        The parser.
    """
    top = argparse.ArgumentParser(prog="jobs", description=__doc__)
    sub = top.add_subparsers(dest="command", required=True)
    listing = sub.add_parser("list", help="every managed job")
    _ = listing.add_argument(
        "--failed", action="store_true", help="only nonzero last exits"
    )
    show = sub.add_parser("show", help="one job with its log tail")
    _ = show.add_argument("name", help="label or short name")
    return top


def main(argv: list[str] | None = None) -> int:
    """Parse arguments, run one subcommand and print its JSON.

    Returns:
        The process exit status.
    """
    args = parser().parse_args(argv)
    try:
        if cast("str", args.command) == "show":
            report = cmd_show(cast("str", args.name))
        else:
            report = cmd_list(only_failed=cast("bool", args.failed))
    except JobsError as err:
        print(json.dumps({"error": str(err)}), file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
