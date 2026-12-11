"""Behavior of the jobs CLI, run end to end with fake service tooling."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from typing import cast

import pytest

SCRIPT = Path(__file__).parents[1] / "jobs.py"
FAKE = """#!/bin/sh
d=$FAKE_DIR
key=$(basename "$0")
for a in "$@"; do key="$key.$a"; done
key=$(printf '%s' "$key" | tr / _)
echo "$(basename "$0") $*" >> "$d/calls"
f="$d/$key.out"
if [ -e "$f" ]; then cat "$f"; fi
if [ -e "$d/$key.rc" ]; then exit "$(cat "$d/$key.rc")"; fi
exit 0
"""
# Run the real script with the platform faked at the edge.
LAUNCHER = """
import runpy, sys
sys.platform = sys.argv[1]
sys.argv = sys.argv[2:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""
UID = os.getuid()
HOME_LABEL = "org.nix-community.home.vendored-update"
DAEMON_LABEL = "org.nixos.nix-gc"
LIST_OUT = f"PID\tStatus\tLabel\n-\t0\t{HOME_LABEL}\n-\t0\tcom.apple.unrelated\n"
PRINT_OK = """gui/x = {
	state = not running
	runs = 5
	last exit code = 123
	stdout path = LOGPATH
}
"""
PRINT_NEVER = """x = {
	state = running
	last exit code = (never exited)
	pid = 1
}
"""
PRINT_RECOVERED = """x = {
	state = running
	runs = 2
	pid = 1402
	last exit code = 1
}
"""
OTHER_UNIT = """FragmentPath=/nix/store/other.service
ActiveState=active
ExecMainStatus=0
NRestarts=0
MainPID=77
"""

type Object = dict[str, object]


def key(*parts: str) -> str:
    return ".".join(parts).replace("/", "_")


def reply(root: Path, name: str, out: str = "", *, rc: int = 0) -> None:
    _ = (root / f"{name}.out").write_text(out, encoding="utf-8")
    _ = (root / f"{name}.rc").write_text(str(rc), encoding="utf-8")


@pytest.fixture
def box(tmp_path: Path) -> Path:
    """Build a sandbox of fake executables first on PATH.

    Returns:
        The sandbox root.
    """
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name in ("launchctl", "systemctl", "journalctl"):
        fake = bin_dir / name
        _ = fake.write_text(FAKE, encoding="utf-8")
        fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    return tmp_path


def run_cli(
    box: Path,
    *args: str,
    platform: str = "darwin",
    home: Path | None = None,
    path: str | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run jobs.py with the fakes first on PATH and a faked platform.

    Returns:
        The completed process.
    """
    env = {
        **os.environ,
        "FAKE_DIR": str(box),
        "PATH": path or f"{box / 'bin'}{os.pathsep}{os.environ['PATH']}",
        "JOBS_DAEMON_DIR": str(box / "daemons"),
    }
    if home is not None:
        env["HOME"] = str(home)
    return subprocess.run(  # noqa: S603 - test harness argv
        [sys.executable, "-c", LAUNCHER, platform, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )


def report(done: subprocess.CompletedProcess[str]) -> Object:
    """Parse a report that must have been printed.

    Returns:
        The parsed object.
    """
    assert done.returncode == 0, done.stderr
    return cast("Object", json.loads(done.stdout))


def jobs(done: subprocess.CompletedProcess[str]) -> list[Object]:
    """Read the job entries of a list report.

    Returns:
        The entries.
    """
    return cast("list[Object]", report(done)["jobs"])


def error(done: subprocess.CompletedProcess[str]) -> Object:
    """Parse the JSON error of a failing run.

    Returns:
        The parsed object.
    """
    assert done.returncode == 1
    return cast("Object", json.loads(done.stderr))


def darwin_box(box: Path, print_out: str, log: Path | None = None) -> None:
    """Script a one-agent darwin host with one unreadable system daemon."""
    reply(box, key("launchctl", "list"), LIST_OUT)
    text = print_out.replace("LOGPATH", str(log) if log else "/missing.log")
    reply(box, key("launchctl", "print", f"gui/{UID}/{HOME_LABEL}"), text)
    reply(box, key("launchctl", "print", f"system/{DAEMON_LABEL}"), rc=1)
    daemons = box / "daemons"
    daemons.mkdir(exist_ok=True)
    _ = (daemons / f"{DAEMON_LABEL}.plist").write_text("", encoding="utf-8")
    _ = (daemons / "unmanaged.plist").write_text("", encoding="utf-8")


def test_failed_filter_lists_the_failed_job_with_its_exit_code(box: Path) -> None:
    darwin_box(box, PRINT_OK)
    rows = jobs(run_cli(box, "list", "--failed"))
    assert len(rows) == 1
    job = rows[0]
    assert job["label"] == HOME_LABEL
    assert job["domain"] == "gui"
    assert job["state"] == "not running"
    assert job["runs"] == 5
    assert job["lastExit"] == 123


def test_list_includes_never_exited_nulls_and_unreadable_daemons(box: Path) -> None:
    log = box / "vendored.log"
    _ = log.write_text("line\n", encoding="utf-8")
    darwin_box(box, PRINT_NEVER, log)
    rows = jobs(run_cli(box, "list"))
    by_label = {str(row["label"]): row for row in rows}
    agent = by_label[HOME_LABEL]
    assert agent["lastExit"] is None
    assert agent["pid"] == 1
    assert agent["runs"] is None
    assert agent["log"] is None
    assert agent["logBytes"] is None
    daemon = by_label[DAEMON_LABEL]
    assert daemon["domain"] == "system"
    assert daemon["state"] is None
    assert daemon["runs"] is None
    assert daemon["lastExit"] is None
    assert daemon["log"] is None
    assert daemon["logBytes"] is None


def test_list_reports_log_bytes_when_the_log_exists(box: Path) -> None:
    log = box / "vendored.log"
    _ = log.write_text("abcdef\n", encoding="utf-8")
    darwin_box(box, PRINT_OK, log)
    agent = jobs(run_cli(box, "list"))[0]
    assert agent["log"] == str(log)
    assert agent["logBytes"] == 7
    # A zero exit code is not a failure.
    ok = PRINT_OK.replace("last exit code = 123", "last exit code = 0")
    reply(box, key("launchctl", "print", f"gui/{UID}/{HOME_LABEL}"), ok)
    assert jobs(run_cli(box, "list", "--failed")) == []


def test_running_service_after_a_nonzero_exit_is_not_failed(box: Path) -> None:
    """A keepalive daemon launchd restarted after exit 1 has recovered."""
    darwin_box(box, PRINT_RECOVERED)
    (agent,) = (r for r in jobs(run_cli(box, "list")) if r["label"] == HOME_LABEL)
    assert (agent["lastExit"], agent["pid"]) == (1, 1402)
    assert jobs(run_cli(box, "list", "--failed")) == []


def test_show_by_short_name_returns_the_log_tail(box: Path) -> None:
    log = box / "vendored.log"
    lines = [f"line{i}" for i in range(50)]
    _ = log.write_text("\n".join(lines) + "\n", encoding="utf-8")
    darwin_box(box, PRINT_OK, log)
    done = run_cli(box, "show", "vendored-update")
    job = report(done)
    assert job["label"] == HOME_LABEL
    assert job["tail"] == lines[-40:]
    assert job["lastExit"] == 123


def test_show_full_label_matches_and_missing_log_tail_is_null(box: Path) -> None:
    darwin_box(box, PRINT_NEVER)
    job = report(run_cli(box, "show", HOME_LABEL))
    assert job["tail"] is None


def test_show_unreadable_log_tail_is_null(box: Path) -> None:
    log = box / "vendored.log"
    _ = log.write_text("secret\n", encoding="utf-8")
    log.chmod(0)
    darwin_box(box, PRINT_OK, log)
    job = report(run_cli(box, "show", HOME_LABEL))
    assert job["tail"] is None


def test_unknown_name_is_a_json_error(box: Path) -> None:
    darwin_box(box, PRINT_OK)
    err = error(run_cli(box, "show", "nope"))
    assert err == {"error": "unknown job: nope"}


def test_missing_service_tool_is_a_json_error(box: Path) -> None:
    empty = box / "empty"
    empty.mkdir()
    err = error(run_cli(box, "list", path=str(empty)))
    assert err == {"error": "launchctl is not on PATH"}


def test_failing_service_tool_is_a_json_error(box: Path) -> None:
    reply(box, key("launchctl", "list"), rc=1)
    err = error(run_cli(box, "list"))
    assert err == {"error": "launchctl failed: "}


def linux_box(box: Path, home: Path) -> None:
    """Script a linux host with one managed and one unmanaged user unit."""
    units = home / ".config" / "systemd" / "user"
    units.mkdir(parents=True)
    list_key = key(
        "systemctl",
        "--user",
        "list-units",
        "--all",
        "--type=service",
        "--no-legend",
        "--plain",
    )
    listing = "vendored-update.service loaded active exited x\n\nother.service x y\n"
    reply(box, list_key, listing)
    reply(
        box,
        key(
            "systemctl",
            "--user",
            "show",
            "vendored-update.service",
            "-p",
            "FragmentPath,ActiveState,ExecMainStatus,NRestarts,MainPID",
        ),
        "\n".join([
            f"FragmentPath={units}/vendored-update.service",
            "ActiveState=failed",
            "ExecMainStatus=123",
            "NRestarts=2",
            "MainPID=0",
            "junkline",
        ]),
    )
    reply(
        box,
        key(
            "systemctl",
            "--user",
            "show",
            "other.service",
            "-p",
            "FragmentPath,ActiveState,ExecMainStatus,NRestarts,MainPID",
        ),
        OTHER_UNIT,
    )
    reply(
        box,
        key(
            "journalctl",
            "--user",
            "-u",
            "vendored-update.service",
            "-n",
            "40",
            "-o",
            "cat",
        ),
        "first\nlast\n",
    )


def test_linux_list_and_journal_tail(box: Path) -> None:
    home = box / "home"
    home.mkdir()
    linux_box(box, home)
    rows = jobs(run_cli(box, "list", platform="linux", home=home))
    assert len(rows) == 1
    assert rows[0] == {
        "label": "vendored-update.service",
        "domain": "user",
        "state": "failed",
        "pid": None,
        "runs": 2,
        "lastExit": 123,
        "log": None,
        "logBytes": None,
    }
    shown = run_cli(box, "show", "vendored-update", platform="linux", home=home)
    assert report(shown)["tail"] == ["first", "last"]


def test_linux_failed_filter(box: Path) -> None:
    home = box / "home"
    home.mkdir()
    linux_box(box, home)
    rows = jobs(run_cli(box, "list", "--failed", platform="linux", home=home))
    assert len(rows) == 1
