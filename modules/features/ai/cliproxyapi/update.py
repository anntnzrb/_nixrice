#!/usr/bin/env python3
"""Install the latest CLIProxyAPI release, sync its config, restart when needed."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

DEFER_SECONDS = 86400


def now() -> float:
    """Read the current time; tests replace this to control the deferral.

    Returns:
        Seconds since the epoch.
    """
    return time.time()


def run(argv: list[str]) -> subprocess.CompletedProcess[str]:
    """Run a command, capturing its output however it exits.

    Returns:
        The completed process.
    """
    return subprocess.run(  # noqa: S603 - argv built from service configuration
        argv,
        capture_output=True,
        text=True,
        check=False,
    )


def checked(argv: list[str]) -> None:
    """Run a command, inheriting output, failing when it fails."""
    _ = subprocess.run(argv, check=True)  # noqa: S603 - argv built from service configuration


def as_user(account: str, argv: list[str]) -> list[str]:
    """Prefix an argv with the runuser wrap of the service account.

    Returns:
        The wrapped argv.
    """
    return ["runuser", "-u", account, "--", *argv]


def restart_when_release_changed(releases: str, port: str) -> int:
    """Restart the service when it runs an older release binary.

    Established client connections defer the restart for at most a day after
    the release was selected.

    Returns:
        0 on success, the helper's exit status when one fails.
    """
    show = run([
        "systemctl",
        "show",
        "cliproxyapi.service",
        "--property",
        "MainPID",
        "--value",
    ])
    if show.returncode != 0:
        return show.returncode
    pid = show.stdout.strip()
    if pid == "0":
        return 0
    try:
        running_target = str(Path(f"/proc/{pid}/exe").readlink())
    except OSError:
        running_target = ""
    selected = str(Path(releases, "current/cli-proxy-api").resolve())
    if running_target == selected:
        return 0
    probe = run([
        "ss",
        "-Htn",
        "state",
        "established",
        f"( sport = :{port} )",
    ])
    if probe.returncode != 0:
        return probe.returncode
    selected_at = os.lstat(Path(releases) / "current").st_mtime
    if probe.stdout.strip() and now() - selected_at < DEFER_SECONDS:
        message = (
            f"cliproxyapi has established connections on port {port}; deferring restart"
        )
        print(message)
        return 0
    checked(["systemctl", "try-restart", "cliproxyapi.service"])
    return 0


def main(argv: list[str] | None = None) -> int:
    """Install, configure and restart the service when the binary changed.

    Returns:
        The process exit status.
    """
    _ = argv
    env = os.environ
    account = env["CPA_ACCOUNT"]
    releases = env["CPA_RELEASES"]
    runtime_config = env["CPA_RUNTIME_CONFIG"]

    checked(
        as_user(
            account,
            [
                env["CPA_RELEASE"],
                "install",
                "--state",
                releases,
                "--version",
                "latest",
            ],
        )
    )
    configure_argv = as_user(
        account,
        [
            env["CPA_CONFIGURE"],
            "--settings",
            env["CPA_SETTINGS"],
            "--models-cache",
            env["CPA_MODELS_CACHE"],
            "--secrets",
            env["CPA_SECRETS"],
            "--management-key",
            env["CPA_MANAGEMENT_KEY"],
        ],
    )
    if Path(runtime_config).parent.is_dir():
        checked([*configure_argv, "--out", runtime_config])
    else:
        checked(configure_argv)
    return restart_when_release_changed(releases, env["CPA_PORT"])


if __name__ == "__main__":
    sys.exit(main())
