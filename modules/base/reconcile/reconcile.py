"""Reconcile owned system state against the manifest the configuration declares.

Runs as root during nix-darwin activation. The state file records every entry
the configuration owns; entries whose id left the manifest are stale and their
effect is removed here: files are deleted, defaults keys dropped, privacy
grants revoked, launchd services re-enabled and login shells reset. A removal
that fails keeps the entry in the state so the next activation retries it.
"""

from __future__ import annotations

import json
import os
import plistlib
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from pathlib import Path
from typing import TYPE_CHECKING, cast

import liberion

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import IO

type Json = str | int | float | bool | list[Json] | dict[str, Json] | None
type Entry = dict[str, Json]


@dataclass(slots=True)
class Run:
    """One reconciliation pass: fixed inputs plus accumulated outcome."""

    user: str
    as_user: str
    activate_settings: str
    plist_buddy: str
    lsregister: str
    applications: Path
    work: Path
    carried: list[Entry] = dataclass_field(default_factory=list)
    restart: list[str] = dataclass_field(default_factory=list)
    refresh: bool = False


def say(message: str) -> None:
    """Report one line on stderr, prefixed like the other activation logs."""
    _ = sys.stderr.write(f"reconcile: {message}\n")


def call(
    argv: Sequence[str], *, stdin: IO[str] | None = None
) -> subprocess.CompletedProcess[str]:
    """Run one external command, never raising on its exit status.

    Returns:
        The completed process.
    """
    return subprocess.run(  # noqa: S603 - argv built from fixed command names
        list(argv), check=False, capture_output=True, text=True, stdin=stdin
    )


def text_field(entry: Entry, key: str) -> str:
    """Read a string field of an entry; absent or non-string reads as empty.

    Returns:
        The field value, or an empty string.
    """
    value = entry.get(key)
    return value if isinstance(value, str) else ""


def defaults_argv(run_: Run, entry: Entry, args: list[str]) -> list[str]:
    """Build the defaults invocation honoring scope and currentHost.

    Returns:
        The full argv, routed through as-user for user scope.
    """
    argv = list(args)
    if entry.get("currentHost") is True:
        argv.insert(0, "-currentHost")
    if entry.get("scope") == "user":
        return [run_.as_user, "defaults", *argv]
    return ["defaults", *argv]


def run_defaults(
    run_: Run, entry: Entry, args: list[str]
) -> subprocess.CompletedProcess[str]:
    """Run a defaults command for an entry.

    Returns:
        The completed process.
    """
    return call(defaults_argv(run_, entry, args))


def removed(run_: Run, entry: Entry) -> None:
    """Record the restart companions of a successfully removed entry."""
    run_.restart.extend(cast("list[str]", entry["restart"]))


def remove_file(run_: Run, entry: Entry) -> None:
    """Delete an owned file, or keep the entry when the deletion fails."""
    file = text_field(entry, "file")
    if not os.path.lexists(file):
        return
    say(f"removing {file}")
    flags = "-rf" if entry.get("recursive") is True else "-f"
    if call(["rm", flags, "--", file]).returncode == 0:
        removed(run_, entry)
    else:
        run_.carried.append(entry)


def unregistered(result: subprocess.CompletedProcess[str]) -> bool:
    """Tell whether tccutil failed because no installed app has the bundle id.

    Returns:
        True for the Launch Services "not found" status.
    """
    return result.returncode != 0 and "-10814" in result.stdout + result.stderr


def write_placeholder(directory: Path, bundle_id: str) -> Path:
    """Write a minimal app bundle that carries a bundle id.

    Returns:
        The bundle path.
    """
    directory.chmod(0o755)
    app = directory / "Placeholder.app"
    executable = app / "Contents" / "MacOS" / "placeholder"
    executable.parent.mkdir(parents=True)
    _ = executable.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    executable.chmod(0o755)
    _ = (app / "Contents" / "Info.plist").write_bytes(
        plistlib.dumps({
            "CFBundleIdentifier": bundle_id,
            "CFBundleExecutable": "placeholder",
            "CFBundleName": "placeholder",
            "CFBundlePackageType": "APPL",
            "CFBundleVersion": "1",
        })
    )
    return app


def reset_uninstalled(
    run_: Run, service: str, bundle_id: str
) -> subprocess.CompletedProcess[str]:
    """Reset a grant while a placeholder app holds the uninstalled bundle id.

    Returns:
        The last tccutil result.
    """
    run_.applications.mkdir(exist_ok=True)
    reset = [run_.as_user, "tccutil", "reset", service, bundle_id]
    with tempfile.TemporaryDirectory(
        prefix=".reconcile-", dir=run_.applications
    ) as directory:
        app = str(write_placeholder(Path(directory), bundle_id))
        _ = call([run_.as_user, run_.lsregister, "-f", app])
        result = call(reset)
        for _attempt in range(3):
            if not unregistered(result):
                break
            time.sleep(0.5)
            result = call(reset)
        _ = call([run_.as_user, run_.lsregister, "-u", app])
    return result


def remove_privacy(run_: Run, entry: Entry) -> None:
    """Revoke a TCC grant; failures stay for retry unless no app can hold it."""
    service = text_field(entry, "service")
    bundle_id = text_field(entry, "bundleId")
    result = call([run_.as_user, "tccutil", "reset", service, bundle_id])
    if unregistered(result):
        # tccutil only resolves registered apps, but the grant outlives the app.
        result = reset_uninstalled(run_, service, bundle_id)
    if result.returncode == 0:
        say(f"revoked {service} for {bundle_id}")
        return
    if unregistered(result):
        say(f"macOS cannot find {bundle_id}, leaving its {service} grant behind")
        return
    say(f"could not revoke {service} for {bundle_id}")
    run_.carried.append(entry)


def remove_launchd_disabled(run_: Run, entry: Entry) -> None:
    """Re-enable a launchd service the configuration no longer disables."""
    label = text_field(entry, "label")
    uid = call(["id", "-u", run_.user])
    enabled = (
        uid.returncode == 0
        and call([
            run_.as_user,
            "launchctl",
            "enable",
            f"gui/{uid.stdout.strip()}/{label}",
        ]).returncode
        == 0
    )
    if not enabled:
        say(f"could not enable {label}")
        run_.carried.append(entry)


def remove_shell(run_: Run, entry: Entry) -> None:
    """Reset the login shell to /bin/zsh when it still is the owned one."""
    shell = text_field(entry, "shell")
    current = call(["dscl", ".", "-read", f"/Users/{run_.user}", "UserShell"])
    if current.returncode != 0:
        run_.carried.append(entry)
        return
    if current.stdout.strip().removeprefix("UserShell: ") != shell:
        return
    say(f"resetting the login shell of {run_.user} to /bin/zsh")
    result = call([
        "dscl",
        ".",
        "-create",
        f"/Users/{run_.user}",
        "UserShell",
        "/bin/zsh",
    ])
    if result.returncode != 0:
        run_.carried.append(entry)


def remove_nested_default(
    run_: Run, entry: Entry, domain: str, key: str, nested: str
) -> bool:
    """Delete a nested key of a defaults dictionary through PlistBuddy.

    Returns:
        Whether the entry is done: removed, or nothing left to remove.
    """
    plist = run_.work / "domain.plist"
    exported = run_defaults(run_, entry, ["export", domain, "-"])
    if exported.returncode != 0:
        run_.carried.append(entry)
        return True
    _ = plist.write_text(exported.stdout, encoding="utf-8")
    probe = call([run_.plist_buddy, "-c", f"Print :{key}{nested}", str(plist)])
    if probe.returncode != 0:
        return True
    say(f"removing {domain} {key}{nested}")
    deleted = call([run_.plist_buddy, "-c", f"Delete :{key}{nested}", str(plist)])
    if deleted.returncode == 0:
        with plist.open(encoding="utf-8") as handle:
            imported = call(
                defaults_argv(run_, entry, ["import", domain, "-"]), stdin=handle
            )
        if imported.returncode == 0:
            return False
    run_.carried.append(entry)
    return True


def remove_default(run_: Run, entry: Entry) -> None:
    """Delete an owned defaults key, refreshing user settings on success."""
    domain = text_field(entry, "domain")
    key = text_field(entry, "key")
    # An unreadable domain (missing, or behind TCC) cannot be checked: keep owning it.
    if run_defaults(run_, entry, ["read", domain]).returncode != 0:
        run_.carried.append(entry)
        return
    path = entry.get("path")
    nested = "".join(f":{part}" for part in path) if isinstance(path, list) else ""
    if nested:
        done = remove_nested_default(run_, entry, domain, key, nested)
    else:
        done = True
        if run_defaults(run_, entry, ["read", domain, key]).returncode == 0:
            say(f"removing {domain} {key}")
            if run_defaults(run_, entry, ["delete", domain, key]).returncode == 0:
                done = False
            else:
                run_.carried.append(entry)
    if done:
        return
    run_.refresh = True
    removed(run_, entry)


def dispatch(run_: Run, entry: Entry) -> None:
    """Remove one stale entry by kind, carrying what cannot be removed."""
    kind = text_field(entry, "kind")
    if kind == "file":
        remove_file(run_, entry)
    elif kind == "defaults":
        remove_default(run_, entry)
    elif kind == "privacy":
        remove_privacy(run_, entry)
    elif kind == "launchdDisabled":
        remove_launchd_disabled(run_, entry)
    elif kind == "shell":
        remove_shell(run_, entry)
    else:
        say(f"unknown kind {kind}, keeping it")
        run_.carried.append(entry)


def write_entries(state: Path, entries: list[Entry]) -> None:
    """Write entries deduplicated by id, sorted, first occurrence winning."""
    combined = sorted(entries, key=lambda entry: text_field(entry, "id"))
    seen: set[str] = set()
    unique: list[Entry] = []
    for entry in combined:
        identifier = text_field(entry, "id")
        if identifier in seen:
            continue
        seen.add(identifier)
        unique.append(entry)
    liberion.write_json(state, cast("list[Json]", unique), mode=0o644)


def main(argv: list[str] | None = None) -> int:
    """Run the command line.

    Returns:
        The process exit code.
    """
    args = sys.argv[1:] if argv is None else argv
    state = Path(args[0])
    manifest = Path(args[1])
    user, as_user, activate_settings, plist_buddy, lsregister, applications = args[2:8]

    manifest_entries = cast(
        "list[Entry]", json.loads(manifest.read_text(encoding="utf-8"))
    )
    with tempfile.TemporaryDirectory() as work:
        run_ = Run(
            user,
            as_user,
            activate_settings,
            plist_buddy,
            lsregister,
            Path(applications),
            Path(work),
        )
        if state.exists():
            entries = cast("list[Entry]", json.loads(state.read_text(encoding="utf-8")))
            ids = {text_field(entry, "id") for entry in manifest_entries}
            for entry in entries:
                if text_field(entry, "id") not in ids:
                    dispatch(run_, entry)

    if run_.refresh:
        _ = subprocess.run(  # noqa: S603 - fixed pair of activation helpers
            [as_user, activate_settings], check=False, capture_output=True
        )
    for name in sorted(set(run_.restart)):
        _ = subprocess.run(  # noqa: S603 - fixed command on the activation PATH
            ["killall", "-q", name],  # noqa: S607 - resolved on the activation PATH
            check=False,
            capture_output=True,
        )
    write_entries(state, [*manifest_entries, *run_.carried])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
