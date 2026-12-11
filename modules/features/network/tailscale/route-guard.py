#!/usr/bin/env python3
"""Install the tailscale CGNAT route when macOS drops it."""

from __future__ import annotations

import subprocess
import sys

IFCONFIG = "/sbin/ifconfig"
NETSTAT = "/usr/sbin/netstat"
ROUTE = "/sbin/route"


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


def main(argv: list[str] | None = None) -> int:
    """Add the 100.64/10 route through the tailscale interface when missing.

    Returns:
        The process exit status.
    """
    _ = argv
    ts_iface = ""
    other_cgnat = False
    for iface in capture(IFCONFIG, "-l").split():
        addrs = capture(IFCONFIG, iface)
        if "inet 100." not in addrs:
            continue
        if "inet6 fd7a:115c:a1e0" in addrs:
            ts_iface = iface
        else:
            other_cgnat = True
    if not ts_iface or other_cgnat:
        return 0
    for line in capture(NETSTAT, "-rn", "-f", "inet").splitlines():
        fields = line.split()
        if fields and fields[0] == "100.64/10":
            return 0
    return subprocess.run(  # noqa: S603 - fixed argv
        [ROUTE, "-q", "-n", "add", "-inet", "100.64.0.0/10", "-iface", ts_iface],
        check=False,
    ).returncode


if __name__ == "__main__":
    sys.exit(main())
