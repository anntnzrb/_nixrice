"""Behavior of reconcile.py driven through its command line with fake executables."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Protocol, cast, final

import pytest

from conftest import load_module, shell_script

type Json = str | int | float | bool | list[Json] | dict[str, Json] | None

SCRIPT = Path(__file__).parents[1] / "reconcile.py"

FAKE_DEFAULTS = f"""\
#!{sys.executable}
import json
import os
import sys

argv = sys.argv[1:]
if argv[0] == "-currentHost":
    argv = argv[1:]
command, domain = argv[0], argv[1]
rest = argv[2:]
if command in os.environ.get("DEFAULTS_FAIL", "").split(","):
    sys.exit(1)


def load():
    try:
        with open(domain, encoding="utf-8") as handle:
            return json.load(handle)
    except OSError:
        sys.exit(1)


if command == "read":
    data = load()
    if not rest:
        print(json.dumps(data))
    elif rest[0] in data:
        value = data[rest[0]]
        print(value if isinstance(value, str) else json.dumps(value))
    else:
        sys.exit(1)
elif command == "delete":
    data = load()
    data.pop(rest[0], None)
    with open(domain, "w", encoding="utf-8") as handle:
        json.dump(data, handle)
elif command == "export":
    try:
        with open(domain, encoding="utf-8") as handle:
            sys.stdout.write(handle.read())
    except OSError:
        sys.exit(1)
elif command == "import":
    with open(domain, "w", encoding="utf-8") as handle:
        handle.write(sys.stdin.read())
else:
    sys.exit(1)
"""

FAKE_PLIST_BUDDY = f"""\
#!{sys.executable}
import json
import os
import sys

spec = sys.argv[2]
command, _, raw = spec.partition(" ")
path = raw[1:].split(":") if raw.startswith(":") else raw.split(":")
file = sys.argv[3]
if command in os.environ.get("PLIST_BUDDY_FAIL", "").split(","):
    sys.exit(1)
with open(file, encoding="utf-8") as handle:
    data = json.load(handle)
if command == "Print":
    value = data
    for part in path:
        if not isinstance(value, dict) or part not in value:
            sys.exit(1)
        value = value[part]
    print(value if isinstance(value, str) else json.dumps(value))
elif command == "Delete":
    target = data
    for part in path[:-1]:
        target = target[part]
    if isinstance(target, dict):
        target.pop(path[-1], None)
    with open(file, "w", encoding="utf-8") as handle:
        json.dump(data, handle)
else:
    sys.exit(1)
"""


def write_fake(path: Path, body: str) -> Path:
    """Write an executable script with the shebang it carries.

    Returns:
        The same path.
    """
    _ = path.write_text(body, encoding="utf-8")
    path.chmod(0o755)
    return path


def as_json(text: str) -> list[dict[str, Json]]:
    """Narrow a state file's JSON to a list of entries.

    Returns:
        The parsed entries.
    """
    return cast("list[dict[str, Json]]", json.loads(text))


def entry(**fields: Json) -> dict[str, Json]:
    """Build one state entry.

    Returns:
        The entry dictionary.
    """
    return dict(fields)


def file_entry(
    identifier: str, file: Path, restart: list[str], *, recursive: bool = False
) -> dict[str, Json]:
    """Build a file ownership entry.

    Returns:
        The entry dictionary.
    """
    companions = cast("Json", [str(name) for name in restart])
    result = entry(kind="file", id=identifier, file=str(file), restart=companions)
    if recursive:
        result["recursive"] = True
    return result


def defaults_entry(  # noqa: PLR0913 - each argument is one manifest field
    identifier: str,
    domain: Path,
    key: str,
    path: list[str] | None,
    *,
    scope: str = "system",
    current_host: bool = False,
) -> dict[str, Json]:
    """Build a defaults ownership entry.

    Returns:
        The entry dictionary.
    """
    result = entry(
        kind="defaults",
        id=identifier,
        domain=str(domain),
        key=key,
        scope=scope,
        currentHost=current_host,
        restart=[],
    )
    if path is not None:
        result["path"] = list(path)
    return result


PRIVACY = cast(
    "dict[str, Json]",
    {
        "kind": "privacy",
        "id": "grant",
        "service": "Accessibility",
        "bundleId": "com.example.Removed",
        "restart": [],
    },
)
SHELL_ENTRY = cast(
    "dict[str, Json]",
    {
        "kind": "shell",
        "id": "shell",
        "shell": "/run/current-system/sw/bin/bash",
        "restart": [],
    },
)
LAUNCHD_ENTRY = cast(
    "dict[str, Json]",
    {
        "kind": "launchdDisabled",
        "id": "launchd",
        "label": "com.example.Removed",
        "restart": [],
    },
)
MYSTERY = cast("dict[str, Json]", {"kind": "mystery", "id": "mystery", "restart": []})


@final
class Rig:
    """One temporary activation playground: fake executables, state and manifest."""

    def __init__(self, root: Path) -> None:
        """Build the rig under root."""
        self.root = root
        self.bin = root / "bin"
        self.bin.mkdir()
        self.user = os.environ.get("USER") or "root"
        self.uid = os.getuid()
        self.as_user = self.bin / "as-user"
        self.activate_settings = self.bin / "activate-settings"
        self.plist_buddy = self.bin / "PlistBuddy"
        self.lsregister = self.bin / "lsregister"
        self.applications = root / "Applications"
        self.registered = root / "registered"
        self.as_user_log = root / "as-user.log"
        self.refreshed = root / "refreshed"
        self.tcc_result = root / "tcc-result"
        self.dscl_shell = root / "login-shell"
        self.launchctl_result = root / "launchctl-result"
        self.launchctl_args = root / "launchctl-args"
        self.killall_log = root / "killall.log"
        self.manifest = root / "manifest.json"
        _ = self.manifest.write_text("[]\n", encoding="utf-8")

        _ = shell_script(
            self.as_user,
            f'printf "%s\\n" "$*" >>"{self.as_user_log}"\nexec "$@"',
        )
        _ = shell_script(self.activate_settings, f'touch "{self.refreshed}"')
        tccutil = (
            f'[ ! -e "{self.registered}" ] || {{ cat "{self.registered}"; exit 0; }}\n'
            'r=$(cat "$TCC_RESULT"); printf "%s\\n" "$r" >&2; [ "$r" = success ]'
        )
        _ = shell_script(self.bin / "tccutil", tccutil)
        lsregister = (
            '[ -z "$LS_FAIL" ] || exit 0\n'
            f'if [ "$1" = -f ]; then cp "$2/Contents/Info.plist" "{self.registered}"\n'
            f'else rm -f "{self.registered}"; fi'
        )
        _ = shell_script(self.lsregister, lsregister)
        readline = f'printf "UserShell: %s\\n" "$(cat "{self.dscl_shell}")"'
        writeline = f'printf "%s\\n" "$5" >"{self.dscl_shell}"'
        dscl = (
            f'[ -e "{self.dscl_shell}" ] || exit 1\n'
            f'if [ "$2" = -read ]; then {readline}\n'
            f'else [ -z "$DSCL_FAIL_CREATE" ] || exit 1; {writeline}\n'
            "fi"
        )
        _ = shell_script(self.bin / "dscl", dscl)
        _ = shell_script(
            self.bin / "launchctl",
            'printf "%s\\n" "$@" >"$LA_ARGS"; [ "$(cat "$LA_RESULT")" = success ]',
        )
        _ = shell_script(
            self.bin / "killall",
            f'printf "%s\\n" "$2" >>"{self.killall_log}"\nexit 1',
        )
        real_rm = shutil.which("rm")
        assert real_rm is not None
        _ = shell_script(
            self.bin / "id",
            f'[ -z "$ID_FAIL" ] || exit 1\nprintf "%s\\n" "{self.uid}"',
        )
        _ = shell_script(
            self.bin / "rm",
            f'[ -z "$RM_FAIL" ] || exit 1\nexec "{real_rm}" "$@"',
        )
        _ = write_fake(self.bin / "defaults", FAKE_DEFAULTS)
        _ = write_fake(self.plist_buddy, FAKE_PLIST_BUDDY)

    def write_manifest(self, entries: list[dict[str, Json]]) -> None:
        """Replace the manifest."""
        _ = self.manifest.write_text(json.dumps(entries) + "\n", encoding="utf-8")

    def write_state(self, name: str, entries: list[dict[str, Json]]) -> None:
        """Write a state file."""
        _ = (self.root / name).write_text(json.dumps(entries) + "\n", encoding="utf-8")

    def state(self, name: str) -> list[dict[str, Json]]:
        """Read back a state file.

        Returns:
            The parsed entries.
        """
        return as_json((self.root / name).read_text(encoding="utf-8"))

    def argv(self, state: str) -> list[str]:
        """Build the reconcile command line for a state file.

        Returns:
            The argv without the interpreter.
        """
        return [
            str(SCRIPT),
            str(self.root / state),
            str(self.manifest),
            self.user,
            str(self.as_user),
            str(self.activate_settings),
            str(self.plist_buddy),
            str(self.lsregister),
            str(self.applications),
        ]

    def env(self) -> dict[str, str]:
        """Build the test environment with the fakes first on PATH.

        Returns:
            The environment mapping.
        """
        env = dict(os.environ)
        env["PATH"] = f"{self.bin}:{env.get('PATH', '')}"
        env["PYTHONPATH"] = str(Path(__file__).parents[4] / "lib")
        _ = env.setdefault("TCC_RESULT", str(self.tcc_result))
        _ = env.setdefault("LS_FAIL", "")
        _ = env.setdefault("LA_RESULT", str(self.launchctl_result))
        _ = env.setdefault("LA_ARGS", str(self.launchctl_args))
        _ = env.setdefault("DSCL_FAIL_CREATE", "")
        _ = env.setdefault("ID_FAIL", "")
        _ = env.setdefault("RM_FAIL", "")
        return env

    def run(self, state: str) -> subprocess.CompletedProcess[str]:
        """Run reconcile.py against a state file in the rig.

        Returns:
            The completed process.
        """
        return subprocess.run(  # noqa: S603 - fixed interpreter and script path
            [sys.executable, *self.argv(state)],
            check=False,
            capture_output=True,
            text=True,
            env=self.env(),
        )

    def defaults_domain(self) -> Path:
        """Write a preferences domain holding owned and unrelated keys.

        Returns:
            The domain file path.
        """
        domain = self.root / "preferences"
        _ = domain.write_text(
            json.dumps({
                "owned": 7,
                "unrelated": "keep",
                "dictionary": {"owned": "remove", "unrelated": "preserve"},
            }),
            encoding="utf-8",
        )
        return domain

    def domain_data(self) -> dict[str, Json]:
        """Read the preferences domain back.

        Returns:
            The parsed keys.
        """
        return cast(
            "dict[str, Json]",
            json.loads((self.root / "preferences").read_text(encoding="utf-8")),
        )

    @staticmethod
    def log_lines(path: Path) -> list[str]:
        """Read a fake executable's log.

        Returns:
            The logged lines.
        """
        return path.read_text(encoding="utf-8").splitlines()


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    """Build the rig with every fake executable on PATH.

    Returns:
        The rig.
    """
    return Rig(tmp_path)


def test_privacy_of_an_uninstalled_app_is_revoked(rig: Rig) -> None:
    rig.write_state("state.json", [PRIVACY])
    _ = rig.tcc_result.write_text("Failed to reset: OSStatus -10814\n")
    result = rig.run("state.json")
    assert result.returncode == 0
    assert rig.state("state.json") == []
    assert "revoked Accessibility for com.example.Removed" in result.stderr
    assert not rig.registered.exists()
    assert list(rig.applications.iterdir()) == []
    assert not rig.refreshed.exists()


def test_privacy_drops_a_bundle_id_macos_never_finds(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LS_FAIL", "1")
    rig.write_state("state.json", [PRIVACY])
    _ = rig.tcc_result.write_text("Failed to reset: OSStatus -10814\n")
    result = rig.run("state.json")
    assert result.returncode == 0
    assert rig.state("state.json") == []
    assert "leaving its Accessibility grant behind" in result.stderr
    assert list(rig.applications.iterdir()) == []


def test_privacy_failure_is_carried(rig: Rig) -> None:
    rig.write_state("state.json", [PRIVACY])
    _ = rig.tcc_result.write_text("Failed to reset: service unavailable\n")
    result = rig.run("state.json")
    assert result.returncode == 0
    assert rig.state("state.json") == [PRIVACY]
    assert "could not revoke Accessibility" in result.stderr


def test_privacy_success_removes_the_grant(rig: Rig) -> None:
    rig.write_state("state.json", [PRIVACY])
    _ = rig.tcc_result.write_text("success\n", encoding="utf-8")
    result = rig.run("state.json")
    assert result.returncode == 0
    assert rig.state("state.json") == []
    assert "revoked Accessibility for com.example.Removed" in result.stderr
    # A second run over an empty state stays empty.
    assert rig.run("state.json").returncode == 0
    assert rig.state("state.json") == []


def test_first_run_records_manifest_without_touching_files(rig: Rig) -> None:
    managed = rig.root / "managed"
    _ = managed.write_text("managed\n", encoding="utf-8")
    rig.write_manifest([file_entry("file", managed, [])])
    assert rig.run("first-run.json").returncode == 0
    assert managed.read_text(encoding="utf-8") == "managed\n"
    state = rig.state("first-run.json")
    assert state[0]["id"] == "file"


def test_owned_file_removed_unmanaged_file_kept(rig: Rig) -> None:
    managed = rig.root / "managed"
    unmanaged = rig.root / "unmanaged"
    _ = managed.write_text("managed\n", encoding="utf-8")
    _ = unmanaged.write_text("unmanaged\n", encoding="utf-8")
    rig.write_state("state.json", [file_entry("file", managed, [])])
    result = rig.run("state.json")
    assert result.returncode == 0
    assert not managed.exists()
    assert unmanaged.read_text(encoding="utf-8") == "unmanaged\n"
    assert rig.state("state.json") == []
    assert f"reconcile: removing {managed}" in result.stderr


def test_file_removal_failure_is_carried(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    managed = rig.root / "managed"
    _ = managed.write_text("managed\n", encoding="utf-8")
    target = file_entry("file", managed, [])
    rig.write_state("state.json", [target])
    monkeypatch.setenv("RM_FAIL", "1")
    assert rig.run("state.json").returncode == 0
    assert rig.state("state.json") == [target]


def test_file_already_gone_drops_the_entry(rig: Rig) -> None:
    target = file_entry("file", rig.root / "gone", [])
    rig.write_state("state.json", [target])
    assert rig.run("state.json").returncode == 0
    assert rig.state("state.json") == []


def test_recursive_removal_takes_the_tree(rig: Rig) -> None:
    stable = rig.root / "stable"
    nested = stable / "nested"
    nested.mkdir(parents=True)
    _ = (nested / "t3").write_text("runtime\n", encoding="utf-8")
    unclaimed = rig.root / "unclaimed-runtime"
    unclaimed.mkdir()
    rig.write_manifest([file_entry("stable", stable, [], recursive=True)])
    assert rig.run("runtime.json").returncode == 0
    assert (nested / "t3").is_file()
    rig.write_manifest([])
    assert rig.run("runtime.json").returncode == 0
    assert not stable.exists()
    assert unclaimed.is_dir()
    assert rig.state("runtime.json") == []


def test_broken_state_fails_and_stays_untouched(rig: Rig) -> None:
    broken = rig.root / "broken.json"
    _ = broken.write_text("{invalid\n", encoding="utf-8")
    result = rig.run("broken.json")
    assert result.returncode != 0
    assert broken.read_text(encoding="utf-8") == "{invalid\n"


def test_shell_carried_when_dscl_cannot_read(rig: Rig) -> None:
    rig.write_state("shell.json", [SHELL_ENTRY])
    assert rig.run("shell.json").returncode == 0
    assert rig.state("shell.json") == [SHELL_ENTRY]


def test_shell_matching_is_reset_to_zsh(rig: Rig) -> None:
    rig.write_state("shell.json", [SHELL_ENTRY])
    _ = rig.dscl_shell.write_text("/run/current-system/sw/bin/bash\n")
    result = rig.run("shell.json")
    assert result.returncode == 0
    assert rig.dscl_shell.read_text(encoding="utf-8").strip() == "/bin/zsh"
    assert rig.state("shell.json") == []
    expected = f"reconcile: resetting the login shell of {rig.user} to /bin/zsh"
    assert expected in result.stderr


def test_shell_reset_failure_is_carried(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.write_state("shell.json", [SHELL_ENTRY])
    _ = rig.dscl_shell.write_text("/run/current-system/sw/bin/bash\n")
    monkeypatch.setenv("DSCL_FAIL_CREATE", "1")
    assert rig.run("shell.json").returncode == 0
    assert rig.state("shell.json") == [SHELL_ENTRY]


def test_shell_different_shell_is_left_alone(rig: Rig) -> None:
    rig.write_state("shell.json", [SHELL_ENTRY])
    _ = rig.dscl_shell.write_text("/opt/homebrew/bin/fish\n")
    assert rig.run("shell.json").returncode == 0
    assert (
        rig.dscl_shell.read_text(encoding="utf-8").strip() == "/opt/homebrew/bin/fish"
    )
    assert rig.state("shell.json") == []


def test_shell_entry_matching_manifest_is_not_stale(rig: Rig) -> None:
    """An entry still in the manifest is left in the state untouched."""
    rig.write_state("shell.json", [SHELL_ENTRY])
    rig.write_manifest([SHELL_ENTRY])
    assert rig.run("shell.json").returncode == 0
    assert rig.state("shell.json") == [SHELL_ENTRY]


def test_launchd_failure_is_carried_with_enable_args(rig: Rig) -> None:
    rig.write_state("launchd.json", [LAUNCHD_ENTRY])
    _ = rig.launchctl_result.write_text("failure\n", encoding="utf-8")
    result = rig.run("launchd.json")
    assert result.returncode == 0
    assert rig.state("launchd.json") == [LAUNCHD_ENTRY]
    args = rig.launchctl_args.read_text(encoding="utf-8").splitlines()
    assert args == ["enable", f"gui/{rig.uid}/com.example.Removed"]
    assert "could not enable com.example.Removed" in result.stderr


def test_launchd_success_reenables(rig: Rig) -> None:
    rig.write_state("launchd.json", [LAUNCHD_ENTRY])
    _ = rig.launchctl_result.write_text("success\n", encoding="utf-8")
    assert rig.run("launchd.json").returncode == 0
    assert rig.state("launchd.json") == []


def test_launchd_uid_failure_is_carried(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.write_state("launchd.json", [LAUNCHD_ENTRY])
    _ = rig.launchctl_result.write_text("success\n", encoding="utf-8")
    monkeypatch.setenv("ID_FAIL", "1")
    assert rig.run("launchd.json").returncode == 0
    assert rig.state("launchd.json") == [LAUNCHD_ENTRY]


def test_defaults_removal_roundtrip(rig: Rig) -> None:
    domain = rig.defaults_domain()
    rig.write_manifest([
        defaults_entry("key", domain, "owned", [], scope="user"),
        defaults_entry("nested", domain, "dictionary", ["owned"]),
    ])
    assert rig.run("state.json").returncode == 0
    # First run only records ownership; nothing is removed yet.
    assert rig.domain_data()["owned"] == 7

    rig.write_manifest([])
    result = rig.run("state.json")
    assert result.returncode == 0
    data = rig.domain_data()
    assert "owned" not in data
    assert data["unrelated"] == "keep"
    assert data["dictionary"] == {"unrelated": "preserve"}
    assert rig.refreshed.exists()
    log = rig.log_lines(rig.as_user_log)
    assert f"defaults read {domain}" in log
    assert str(rig.activate_settings) in log
    assert rig.state("state.json") == []
    # A second run over an empty state stays empty.
    assert rig.run("state.json").returncode == 0
    assert rig.state("state.json") == []


def test_defaults_unreadable_domain_is_carried(rig: Rig) -> None:
    target = defaults_entry("key", rig.root / "missing", "owned", [])
    rig.write_state("state.json", [target])
    assert rig.run("state.json").returncode == 0
    assert rig.state("state.json") == [target]


def test_defaults_absent_flat_key_drops_the_entry(rig: Rig) -> None:
    domain = rig.defaults_domain()
    target = defaults_entry("key", domain, "nothere", [])
    rig.write_state("state.json", [target])
    assert rig.run("state.json").returncode == 0
    assert rig.state("state.json") == []
    assert not rig.refreshed.exists()


def test_defaults_delete_failure_is_carried(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    domain = rig.defaults_domain()
    target = defaults_entry("key", domain, "owned", [])
    rig.write_state("state.json", [target])
    monkeypatch.setenv("DEFAULTS_FAIL", "delete")
    assert rig.run("state.json").returncode == 0
    assert rig.state("state.json") == [target]


def test_defaults_export_failure_is_carried(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    domain = rig.defaults_domain()
    target = defaults_entry("nested", domain, "dictionary", ["owned"])
    rig.write_state("state.json", [target])
    monkeypatch.setenv("DEFAULTS_FAIL", "export")
    assert rig.run("state.json").returncode == 0
    assert rig.state("state.json") == [target]


def test_defaults_absent_nested_key_drops_the_entry(rig: Rig) -> None:
    domain = rig.defaults_domain()
    target = defaults_entry("nested", domain, "dictionary", ["nothere"])
    rig.write_state("state.json", [target])
    assert rig.run("state.json").returncode == 0
    assert rig.state("state.json") == []


def test_defaults_plistbuddy_delete_failure_is_carried(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    domain = rig.defaults_domain()
    target = defaults_entry("nested", domain, "dictionary", ["owned"])
    rig.write_state("state.json", [target])
    monkeypatch.setenv("PLIST_BUDDY_FAIL", "Delete")
    assert rig.run("state.json").returncode == 0
    assert rig.state("state.json") == [target]


def test_defaults_import_failure_is_carried(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    domain = rig.defaults_domain()
    target = defaults_entry("nested", domain, "dictionary", ["owned"])
    rig.write_state("state.json", [target])
    monkeypatch.setenv("DEFAULTS_FAIL", "import")
    assert rig.run("state.json").returncode == 0
    assert rig.state("state.json") == [target]


def test_defaults_current_host_removal(rig: Rig) -> None:
    domain = rig.defaults_domain()
    target = defaults_entry("key", domain, "owned", [], scope="user", current_host=True)
    rig.write_state("state.json", [target])
    assert rig.run("state.json").returncode == 0
    assert "owned" not in rig.domain_data()
    assert rig.state("state.json") == []
    log = rig.log_lines(rig.as_user_log)
    assert f"defaults -currentHost read {domain}" in log


def test_defaults_entry_without_path_key(rig: Rig) -> None:
    domain = rig.defaults_domain()
    target = defaults_entry("key", domain, "owned", None)
    rig.write_state("state.json", [target])
    assert rig.run("state.json").returncode == 0
    assert rig.state("state.json") == []


def test_unknown_kind_is_kept(rig: Rig) -> None:
    rig.write_state("state.json", [MYSTERY])
    result = rig.run("state.json")
    assert result.returncode == 0
    assert rig.state("state.json") == [MYSTERY]
    assert "reconcile: unknown kind mystery, keeping it" in result.stderr


def test_restart_companions_are_killed_once_sorted(rig: Rig) -> None:
    one = rig.root / "one"
    two = rig.root / "two"
    _ = one.write_text("1\n", encoding="utf-8")
    _ = two.write_text("2\n", encoding="utf-8")
    rig.write_state(
        "state.json",
        [
            file_entry("a", one, ["Finder", "Dock"]),
            file_entry("b", two, ["Dock"]),
        ],
    )
    assert rig.run("state.json").returncode == 0
    assert rig.log_lines(rig.killall_log) == ["Dock", "Finder"]
    assert rig.state("state.json") == []


def test_manifest_entries_are_sorted_by_id(rig: Rig) -> None:
    rig.write_manifest([
        file_entry("zzz", Path("/x"), []),
        file_entry("aaa", Path("/y"), []),
    ])
    assert rig.run("state.json").returncode == 0
    state = rig.state("state.json")
    assert [str(target["id"]) for target in state] == ["aaa", "zzz"]


def test_duplicate_carried_entries_are_deduplicated(rig: Rig) -> None:
    rig.write_state("state.json", [MYSTERY, dict(MYSTERY)])
    assert rig.run("state.json").returncode == 0
    assert rig.state("state.json") == [MYSTERY]


class Reconcile(Protocol):
    """The parts of reconcile.py these tests call."""

    def main(self, argv: list[str] | None = None) -> int: ...


def reconcile_module() -> Reconcile:
    """Return the loaded reconcile module with its type narrowed.

    Returns:
        The module.
    """
    return cast("Reconcile", cast("object", load_module("reconcile", SCRIPT)))


def test_main_with_explicit_argv_in_process(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """In-process main() covers the argv-passed branch of the entry point."""
    rig.write_state("state.json", [MYSTERY])
    for key, value in rig.env().items():
        monkeypatch.setenv(key, value)
    assert reconcile_module().main(rig.argv("state.json")[1:]) == 0
    assert rig.state("state.json") == [MYSTERY]
