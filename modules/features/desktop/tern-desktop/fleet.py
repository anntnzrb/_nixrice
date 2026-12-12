"""Set up Tern on fleet hosts and update them once this machine's build has soaked.

A host missing from `tern remote hosts` is set up at once. A saved host is
updated with `tern remote update` once the local Tern has run the same version
for `TERN_SOAK` seconds, at most once per local version.
"""

from __future__ import annotations

import os
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from liberion import file_lock, read_json_object, write_json

if TYPE_CHECKING:
    from liberion import JsonObject


@dataclass
class State:
    """What the job remembers between runs."""

    version: str
    since: float
    updated: dict[str, str] = field(default_factory=dict)


def say(message: str) -> None:
    """Log one line to the job's log."""
    print(message, flush=True)


def tern(*args: str) -> subprocess.CompletedProcess[str]:
    """Run the local Tern for at most `TERN_TIMEOUT` seconds.

    Returns:
        The completed process; a missing binary or a timeout fails with status 1.
    """
    argv = [os.environ["TERN"], *args]
    try:
        return subprocess.run(  # noqa: S603 - TERN comes from the job's configuration
            argv,
            capture_output=True,
            text=True,
            check=False,
            timeout=int(os.environ["TERN_TIMEOUT"]),
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return subprocess.CompletedProcess(argv, 1, "", str(error))


def save(path: Path, state: State) -> None:
    """Persist the state, so a run killed midway keeps the soak and finished hosts."""
    updated: JsonObject = dict(state.updated)
    write_json(
        path, {"version": state.version, "since": state.since, "updated": updated}
    )


def saved_hosts(listing: str) -> set[str]:
    """Read the host names `tern remote hosts` prints after each address.

    Returns:
        The saved host names.
    """
    return {
        fields[-1]
        for line in listing.splitlines()
        if len(fields := line.split("\t")) > 1
    }


def load(path: Path, version: str) -> State:
    """Read the saved state, starting over when the local version changed.

    Returns:
        The state for `version`.
    """
    data = read_json_object(path)
    if data is not None and data.get("version") == version:
        since = data.get("since")
        updated = data.get("updated")
        if isinstance(since, int | float) and isinstance(updated, dict):
            return State(
                version,
                float(since),
                {host: done for host, done in updated.items() if isinstance(done, str)},
            )
    return State(version, time.time())


def reconcile(path: Path) -> int:
    """Set up and update every configured host.

    Returns:
        0 when every host is set up and current, 1 otherwise.
    """
    probe = tern("--version")
    listing = tern("remote", "hosts")
    if probe.returncode != 0 or listing.returncode != 0:
        say(f"tern failed: {(probe.stderr + listing.stderr).strip()}")
        return 1
    state = load(path, probe.stdout.strip())
    save(path, state)
    saved = saved_hosts(listing.stdout)
    soaked = time.time() - state.since >= int(os.environ["TERN_SOAK"])
    failed = False
    for host in os.environ["TERN_FLEET"].split():
        if host not in saved:
            action = "setup"
        elif soaked and state.updated.get(host) != state.version:
            action = "update"
        else:
            continue
        result = tern("remote", action, host)
        output = (result.stdout + result.stderr).strip()
        if result.returncode == 0:
            state.updated[host] = state.version
            save(path, state)
            say(f"{host}: {output.splitlines()[-1] if output else action + ' done'}")
        else:
            failed = True
            say(f"{host}: {action} failed: {output}")
    return 1 if failed else 0


def main() -> int:
    """Run once unless another run holds the lock.

    Returns:
        The process exit status.
    """
    state_home = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local/state")
    directory = Path(state_home) / "tern-fleet"
    with file_lock(directory / "lock", wait=False) as held:
        if not held:
            say("another run holds the lock")
            return 0
        return reconcile(directory / "state.json")


if __name__ == "__main__":
    raise SystemExit(main())
