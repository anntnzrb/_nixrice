"""Behavior of t3ctl through its command line, against a temporary T3 home."""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
from contextlib import ExitStack, closing
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import TYPE_CHECKING, cast, override

import pytest

from conftest import json_at as at
from conftest import json_obj as obj
from conftest import loopback_server, shell_script, static_get_server

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

type Json = str | int | float | bool | list[Json] | dict[str, Json] | None

SCRIPT = Path(__file__).parents[1] / "cli.py"
# Run the real script with the clock faked: a wait ends at once, and a server that
# was still starting is up after it.
LAUNCHER = """
import os, pathlib, runpy, sys, time
runtime = pathlib.Path(os.environ["T3CODE_HOME"], "userdata/server-runtime.json")
late = runtime.with_suffix(".late")
time.sleep = lambda _seconds: late.exists() and late.rename(runtime)
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""
VERSION = "0.0.1-nightly.1"
UNREACHABLE = "http://127.0.0.1:1/v1"
CATALOG: Json = {
    "data": [
        {"id": "gpt-x", "display_name": "GPT X", "owned_by": "openai"},
        {"id": "claude-y", "owned_by": "anthropic"},
    ]
}
GPT_ONLY: Json = [{"slug": "gpt-x", "name": "GPT X"}]
ENABLED_CLAUDE: Json = {"claudeAgent": {"driver": "claudeAgent", "enabled": True}}
CLIENT_SETTINGS: dict[str, Json] = {"followUpBehavior": "steer", "wordWrap": True}


@pytest.fixture
def serve() -> Iterator[Callable[[bytes, int], str]]:
    with ExitStack() as stack:

        def start(body: bytes, status: int) -> str:
            handler = static_get_server({}, default=(status, body))
            server = stack.enter_context(loopback_server(handler))
            return f"http://127.0.0.1:{server.server_port}/v1"

        yield start


@pytest.fixture
def gateway(serve: Callable[[bytes, int], str]) -> str:
    return serve(json.dumps(CATALOG).encode(), 200)


def install_runtime(home: Path, log: Path) -> None:
    version_dir = home / "runtime" / "versions" / VERSION
    version_dir.mkdir(parents=True)
    _ = (version_dir / ".install-complete").write_text(VERSION, encoding="utf-8")
    _ = shell_script(version_dir / "t3", f'echo "$@" >> {log}')
    _ = (home / "runtime" / "service-state.json").write_text(
        json.dumps({"activeVersion": VERSION}), encoding="utf-8"
    )


def make_home(
    root: Path,
    *,
    busy_status: str | None,
    busy_provider: str = "claudeAgent",
    providers: Json = ENABLED_CLAUDE,
) -> Path:
    home = root / ".t3"
    install_runtime(home, root / "t3.log")
    userdata = home / "userdata"
    userdata.mkdir()
    _ = (userdata / "settings.json").write_text(
        json.dumps({
            "uiOnly": "kept",
            "storageCleanup": {"logsAfterDays": 7, "worktreeOnMerge": False},
            "providerInstances": providers,
        }),
        encoding="utf-8",
    )
    with closing(sqlite3.connect(userdata / "statev2.sqlite")) as conn, conn:
        _ = conn.executescript(
            """
            CREATE TABLE orchestration_v2_projection_runs
                (thread_id, status, provider_instance_id);
            CREATE TABLE orchestration_v2_projection_threads (thread_id, deleted_at);
            CREATE TABLE orchestration_v2_projection_provider_threads
                (thread_id, provider_instance_id, payload_json);
            CREATE TABLE orchestration_v2_projection_subagents
                (thread_id, provider_instance_id, origin, status);
            INSERT INTO orchestration_v2_projection_runs
                VALUES ('a', 'completed', 'claudeAgent');
            INSERT INTO orchestration_v2_projection_threads VALUES ('a', NULL);
            """
        )
        if busy_status is not None:
            _ = conn.execute(
                "INSERT INTO orchestration_v2_projection_runs VALUES ('b', ?, ?)",
                (busy_status, busy_provider),
            )
    return home


def add_provider_thread(
    home: Path,
    payload: str = '{"pendingBackgroundTasks":[{"taskId":"t","kind":"command"}]}',
    *,
    provider: str = "claudeAgent",
    deleted_at: str | None = None,
) -> None:
    database = home / "userdata" / "statev2.sqlite"
    with closing(sqlite3.connect(database)) as conn, conn:
        _ = conn.execute(
            "UPDATE orchestration_v2_projection_threads SET deleted_at = ?",
            (deleted_at,),
        )
        _ = conn.execute(
            """
            INSERT INTO orchestration_v2_projection_provider_threads
                VALUES ('a', ?, ?)
            """,
            (provider, payload),
        )


def add_subagent(home: Path, origin: str, status: str) -> None:
    database = home / "userdata" / "statev2.sqlite"
    with closing(sqlite3.connect(database)) as conn, conn:
        _ = conn.execute(
            """
            INSERT INTO orchestration_v2_projection_subagents
                VALUES ('a', 'claudeAgent', ?, ?)
            """,
            (origin, status),
        )


def fake_npx(root: Path, body: str) -> Path:
    bin_dir = root / "bin"
    bin_dir.mkdir()
    _ = shell_script(bin_dir / "npx", f'echo "$@" >> {root / "npx.log"}\n{body}')
    return bin_dir


def t3ctl(
    home: Path, arguments: list[str], bin_dir: Path | None = None
) -> subprocess.CompletedProcess[str]:
    path = os.environ["PATH"]
    if bin_dir is not None:
        path = f"{bin_dir}{os.pathsep}{path}"
    npx = str(bin_dir / "npx") if bin_dir is not None else "/unused/npx"
    return subprocess.run(  # noqa: S603 - argv built from fixed paths
        [
            *(sys.executable, "-c", LAUNCHER, str(SCRIPT), *arguments),
            *("--channel", "stable", "--npx", npx),
        ],
        env={
            **os.environ,
            "HOME": str(home.parent),
            "T3CODE_HOME": str(home),
            "PATH": path,
            "PYTHONPATH": str(Path(__file__).parents[5] / "lib"),
        },
        capture_output=True,
        text=True,
        check=False,
    )


def run(
    home: Path,
    gateway: str,
    command: str,
    settings: Path,
    bin_dir: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    client_settings = settings.with_name("client-settings.json")
    if not client_settings.exists():
        _ = client_settings.write_text(json.dumps(CLIENT_SETTINGS), encoding="utf-8")
    key_file = settings.with_name("management-key")
    if not key_file.exists():
        _ = key_file.write_text("hub-key\n", encoding="utf-8")
    arguments = [command, "--settings", str(settings), "--gateway", gateway]
    return t3ctl(home, [*arguments, "--management-key", str(key_file)], bin_dir)


@pytest.fixture
def declared(tmp_path: Path) -> Path:
    path = tmp_path / "declared.json"
    _ = path.write_text(
        json.dumps({
            "storageCleanup": {"worktreeOnMerge": True, "worktreeAfterDays": 30}
        }),
        encoding="utf-8",
    )
    return path


def live_settings(home: Path) -> Json:
    text = (home / "userdata" / "settings.json").read_text(encoding="utf-8")
    return cast("Json", json.loads(text))


def claude_config(home: Path) -> dict[str, Json]:
    return obj(at(live_settings(home), "providerInstances", "claudeAgent", "config"))


def completed_runtime(versions: Path, name: str, modified: int = 0) -> Path:
    runtime = versions / name
    runtime.mkdir()
    _ = (runtime / ".install-complete").write_text(f"{name}\n", encoding="utf-8")
    os.utime(runtime, (modified, modified))
    return runtime


@pytest.mark.parametrize("update", [None, "pending", {}, {"status": "completed"}])
def test_prune_keeps_active_and_newest_other_runtime(
    tmp_path: Path, declared: Path, update: Json
) -> None:
    home = make_home(tmp_path, busy_status=None)
    versions = home / "runtime" / "versions"
    for name, modified in (("newest", 300), ("old", 100), ("middle", 200)):
        runtime = versions / name
        runtime.mkdir()
        _ = (runtime / ".install-complete").write_text(name, encoding="utf-8")
        _ = (runtime / "t3").write_text("runtime", encoding="utf-8")
        os.utime(runtime, (modified, modified))
    os.utime(versions / VERSION, (0, 0))
    note = versions / "note.txt"
    _ = note.write_text("keep", encoding="utf-8")
    _ = (home / "runtime" / "service-state.json").write_text(
        json.dumps({"activeVersion": VERSION, "update": update}), encoding="utf-8"
    )
    settings = (home / "userdata" / "settings.json").read_bytes()
    result = run(home, UNREACHABLE, "prune", declared)
    assert result.returncode == 0, result.stderr
    assert {path.name for path in versions.iterdir()} == {VERSION, "newest", "note.txt"}
    assert "removed runtime old" in result.stdout
    assert "removed runtime middle" in result.stdout
    assert (versions / "newest" / "t3").read_text(encoding="utf-8") == "runtime"
    assert note.read_text(encoding="utf-8") == "keep"
    assert (home / "userdata" / "settings.json").read_bytes() == settings
    assert not (tmp_path / "t3.log").exists()
    again = run(home, UNREACHABLE, "prune", declared)
    assert again.returncode == 0, again.stderr
    assert not again.stdout


@pytest.mark.parametrize(
    "state",
    [None, "not json", "[]", "{}", '{"activeVersion":7}', '{"activeVersion":""}'],
)
def test_prune_leaves_runtimes_without_a_valid_active_version(
    tmp_path: Path, declared: Path, state: str | None
) -> None:
    home = make_home(tmp_path, busy_status=None)
    versions = home / "runtime" / "versions"
    _ = completed_runtime(versions, "old")
    _ = completed_runtime(versions, "newest")
    state_path = home / "runtime" / "service-state.json"
    if state is None:
        state_path.unlink()
    else:
        _ = state_path.write_text(state, encoding="utf-8")
    (home / "userdata" / "statev2.sqlite").unlink()
    result = run(home, UNREACHABLE, "prune", declared)
    assert result.returncode == 0, result.stderr
    assert "no active runtime" in result.stdout
    assert {path.name for path in versions.iterdir()} == {VERSION, "old", "newest"}


def test_prune_leaves_runtimes_while_an_update_is_pending(
    tmp_path: Path, declared: Path
) -> None:
    home = make_home(tmp_path, busy_status=None)
    versions = home / "runtime" / "versions"
    _ = completed_runtime(versions, "old")
    _ = completed_runtime(versions, "target")
    _ = (home / "runtime" / "service-state.json").write_text(
        json.dumps({
            "activeVersion": VERSION,
            "update": {"status": "pending", "targetVersion": "target"},
        }),
        encoding="utf-8",
    )
    (home / "userdata" / "statev2.sqlite").unlink()
    result = run(home, UNREACHABLE, "prune", declared)
    assert result.returncode == 0, result.stderr
    assert "update is pending" in result.stdout
    assert {path.name for path in versions.iterdir()} == {VERSION, "old", "target"}


@pytest.mark.parametrize(
    "status", ["queued", "preparing", "starting", "running", "waiting"]
)
def test_prune_postpones_while_a_thread_runs(
    tmp_path: Path, declared: Path, status: str
) -> None:
    home = make_home(tmp_path, busy_status=status)
    versions = home / "runtime" / "versions"
    _ = completed_runtime(versions, "old")
    _ = completed_runtime(versions, "newest")
    result = run(home, UNREACHABLE, "prune", declared)
    assert result.returncode == 0, result.stderr
    assert "postponing" in result.stdout
    assert {path.name for path in versions.iterdir()} == {VERSION, "old", "newest"}


def test_prune_refuses_when_busy_state_is_unreadable(
    tmp_path: Path, declared: Path
) -> None:
    home = make_home(tmp_path, busy_status=None)
    versions = home / "runtime" / "versions"
    _ = completed_runtime(versions, "old")
    _ = completed_runtime(versions, "newest")
    (home / "userdata" / "statev2.sqlite").unlink()
    result = run(home, UNREACHABLE, "prune", declared)
    assert result.returncode == 1
    assert "cannot tell whether threads run" in result.stdout
    assert {path.name for path in versions.iterdir()} == {VERSION, "old", "newest"}


@pytest.mark.parametrize("layout", ["missing", "empty", "active-only"])
def test_prune_handles_versions_without_a_rollback_runtime(
    tmp_path: Path, declared: Path, layout: str
) -> None:
    home = make_home(tmp_path, busy_status=None)
    versions = home / "runtime" / "versions"
    if layout != "active-only":
        (versions / VERSION / "t3").unlink()
        (versions / VERSION / ".install-complete").unlink()
        (versions / VERSION).rmdir()
    if layout == "missing":
        versions.rmdir()
    result = run(home, UNREACHABLE, "prune", declared)
    assert result.returncode == 0, result.stderr
    assert not result.stdout
    if layout == "missing":
        assert not versions.exists()
    else:
        assert {path.name for path in versions.iterdir()} == (
            {VERSION} if layout == "active-only" else set()
        )


@pytest.mark.parametrize(
    "unit_name",
    [
        "Library/LaunchAgents/com.t3tools.t3code.service.plist",
        ".config/systemd/user/t3code.service",
    ],
)
def test_prune_protects_all_service_unit_runtimes(
    tmp_path: Path, declared: Path, unit_name: str
) -> None:
    home = make_home(tmp_path, busy_status=None)
    versions = home / "runtime" / "versions"
    for name, modified in (
        ("installed", 500),
        ("referenced", 400),
        ("rollback", 300),
        ("obsolete", 200),
    ):
        _ = completed_runtime(versions, name, modified)
    unit = tmp_path / unit_name
    unit.parent.mkdir(parents=True)
    _ = unit.write_text(
        "\n".join([
            f"<string>{versions}/installed/t3</string>",
            f'ExecStart="{versions}/referenced/t3" __service-launcher',
        ]),
        encoding="utf-8",
    )
    result = run(home, UNREACHABLE, "prune", declared)
    assert result.returncode == 0, result.stderr
    assert {path.name for path in versions.iterdir()} == {
        VERSION,
        "installed",
        "referenced",
        "rollback",
    }


@pytest.mark.parametrize(
    "kind",
    [
        "symlink",
        "relative",
        "shim",
        "path",
        "custom",
        "outside",
        "binary",
        "dangling",
        "runtime-binary",
    ],
)
def test_prune_protects_launcher_runtime(
    tmp_path: Path, declared: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    home = make_home(tmp_path, busy_status=None)
    versions = home / "runtime" / "versions"
    for name, modified in (("launcher", 300), ("rollback", 200), ("obsolete", 100)):
        runtime = completed_runtime(versions, name, modified)
        _ = (runtime / "t3").write_text("runtime", encoding="utf-8")
        (runtime / "t3").chmod(0o755)
        os.utime(runtime, (modified, modified))
    bin_dir = tmp_path / ("bin" if kind in {"path", "custom"} else ".local/bin")
    bin_dir.mkdir(parents=True)
    launcher = bin_dir / "t3"
    target = versions / "launcher/t3"
    if kind == "runtime-binary":
        _ = target.write_bytes(b"\xff")
    elif kind == "shim":
        _ = launcher.write_text(f'#!/bin/sh\nexec "{target}" "$@"\n', encoding="utf-8")
    elif kind == "binary":
        _ = launcher.write_bytes(b"\xff")
    else:
        if kind == "relative":
            target = Path(os.path.relpath(target, bin_dir))
        elif kind == "outside":
            target = tmp_path / "other-runtime/t3"
        elif kind == "dangling":
            target = versions / "missing/t3"
        launcher.symlink_to(target)
    if kind == "custom":
        monkeypatch.setenv("T3CODE_INSTALL_BIN_DIR", str(bin_dir))
    search_dir = (
        target.parent
        if kind == "runtime-binary"
        else bin_dir
        if kind == "path"
        else None
    )
    result = run(
        home,
        UNREACHABLE,
        "prune",
        declared,
        search_dir,
    )
    assert result.returncode == 0, result.stderr
    expected = (
        {VERSION, "launcher", "rollback"}
        if kind in {"symlink", "relative", "shim", "path", "custom", "runtime-binary"}
        else {VERSION, "launcher"}
    )
    assert {path.name for path in versions.iterdir()} == expected


@pytest.mark.parametrize("kind", ["directory", "unreadable", "fifo"])
def test_prune_skips_invalid_completion_markers(
    tmp_path: Path, declared: Path, kind: str
) -> None:
    home = make_home(tmp_path, busy_status=None)
    versions = home / "runtime" / "versions"
    _ = completed_runtime(versions, "rollback", 200)
    _ = completed_runtime(versions, "obsolete", 100)
    runtime = completed_runtime(versions, "invalid", 300)
    marker = runtime / ".install-complete"
    if kind == "unreadable":
        marker.chmod(0o000)
    else:
        marker.unlink()
        if kind == "directory":
            marker.mkdir()
        else:
            os.mkfifo(marker)
    try:
        result = run(home, UNREACHABLE, "prune", declared)
    finally:
        marker.chmod(0o700)
    assert result.returncode == 0, result.stderr
    assert {path.name for path in versions.iterdir()} == {
        VERSION,
        "rollback",
        "invalid",
    }


@pytest.mark.parametrize(
    "reference_name",
    [
        "Library/LaunchAgents/com.t3tools.t3code.service.plist",
        ".config/systemd/user/t3code.service",
        ".local/bin/t3",
    ],
)
@pytest.mark.parametrize("kind", ["directory", "unreadable"])
def test_prune_refuses_when_runtime_references_are_unreadable(
    tmp_path: Path, declared: Path, reference_name: str, kind: str
) -> None:
    home = make_home(tmp_path, busy_status=None)
    versions = home / "runtime" / "versions"
    _ = completed_runtime(versions, "rollback", 200)
    _ = completed_runtime(versions, "obsolete", 100)
    reference = tmp_path / reference_name
    reference.parent.mkdir(parents=True)
    if kind == "directory":
        reference.mkdir()
    else:
        _ = reference.write_text(f"{versions}/obsolete/t3", encoding="utf-8")
        reference.chmod(0o000)
    try:
        result = run(home, UNREACHABLE, "prune", declared)
    finally:
        reference.chmod(0o700)
    assert result.returncode == 1
    assert "cannot read runtime references" in result.stdout
    assert "not pruning" in result.stdout
    assert {path.name for path in versions.iterdir()} == {
        VERSION,
        "rollback",
        "obsolete",
    }


def test_prune_ignores_incomplete_hidden_and_symlink_entries(
    tmp_path: Path, declared: Path
) -> None:
    home = make_home(tmp_path, busy_status=None)
    versions = home / "runtime" / "versions"
    _ = completed_runtime(versions, "rollback", 200)
    _ = completed_runtime(versions, "obsolete", 100)
    _ = completed_runtime(versions, ".staging-complete", 900)
    for name in (".staging-pending", "incomplete", "mismatch", "non-text"):
        runtime = versions / name
        runtime.mkdir()
        if name == "mismatch":
            _ = (runtime / ".install-complete").write_text("other", encoding="utf-8")
        elif name == "non-text":
            _ = (runtime / ".install-complete").write_bytes(b"\xff")
        os.utime(runtime, (800, 800))
    outside = tmp_path / "outside"
    outside.mkdir()
    _ = (outside / ".install-complete").write_text("linked", encoding="utf-8")
    (versions / "linked").symlink_to(outside, target_is_directory=True)
    (versions / "dangling").symlink_to(tmp_path / "missing", target_is_directory=True)
    result = run(home, UNREACHABLE, "prune", declared)
    assert result.returncode == 0, result.stderr
    assert {path.name for path in versions.iterdir()} == {
        VERSION,
        "rollback",
        ".staging-complete",
        ".staging-pending",
        "incomplete",
        "mismatch",
        "non-text",
        "linked",
        "dangling",
    }
    assert (outside / ".install-complete").read_text(encoding="utf-8") == "linked"
    assert (versions / "linked").is_symlink()
    assert (versions / "dangling").is_symlink()


def test_update_merges_settings_and_restarts_through_t3_when_idle(
    tmp_path: Path, gateway: str, declared: Path
) -> None:
    home = make_home(tmp_path, busy_status=None)
    result = run(home, gateway, "update", declared)
    assert result.returncode == 0, result.stderr

    live = live_settings(home)
    assert at(live, "uiOnly") == "kept"
    assert at(live, "storageCleanup") == {
        "logsAfterDays": 7,
        "worktreeOnMerge": True,
        "worktreeAfterDays": 30,
    }
    assert at(claude_config(home), "customModels") == GPT_ONLY
    assert (tmp_path / "t3.log").read_text(
        encoding="utf-8"
    ) == "update --yes --channel stable\n"


@pytest.mark.parametrize(
    ("gh", "target"),
    [
        ("echo v1.2.3", "1.2.3"),
        ("echo v1.2.3-nightly.20261212.1", "--channel stable"),
        ("exit 1", "--channel stable"),
    ],
)
def test_update_asks_gh_for_the_exact_stable_release(
    tmp_path: Path,
    declared: Path,
    monkeypatch: pytest.MonkeyPatch,
    gh: str,
    target: str,
) -> None:
    fake = tmp_path / "gh"
    _ = shell_script(fake, f'echo "$@" >> {tmp_path / "gh.log"}\n{gh}')
    monkeypatch.setenv("T3_GH", str(fake))
    home = make_home(tmp_path, busy_status=None)
    result = run(home, UNREACHABLE, "update", declared)
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "gh.log").read_text(encoding="utf-8") == (
        "api --hostname github.com "
        "repos/pingdotgg/t3code/releases/latest --jq .tag_name\n"
    )
    assert (tmp_path / "t3.log").read_text(
        encoding="utf-8"
    ) == f"update --yes {target}\n"


@pytest.mark.parametrize("status", ["queued", "running", "waiting"])
def test_update_postpones_while_a_thread_runs(
    tmp_path: Path, gateway: str, declared: Path, status: str
) -> None:
    home = make_home(tmp_path, busy_status=status)
    result = run(home, gateway, "update", declared)
    assert result.returncode == 0, result.stderr
    assert "postponing" in result.stdout
    assert not (tmp_path / "t3.log").exists()
    assert at(live_settings(home), "storageCleanup", "worktreeAfterDays") == 30


def test_update_refuses_when_busy_state_is_unreadable(
    tmp_path: Path, gateway: str, declared: Path
) -> None:
    home = make_home(tmp_path, busy_status=None)
    (home / "userdata" / "statev2.sqlite").unlink()
    result = run(home, gateway, "update", declared)
    assert result.returncode == 1
    assert "cannot tell whether threads run" in result.stdout
    assert not (tmp_path / "t3.log").exists()


def test_update_bootstraps_a_host_without_t3(
    tmp_path: Path, gateway: str, declared: Path
) -> None:
    document = obj(cast("Json", json.loads(declared.read_text(encoding="utf-8"))))
    _ = declared.write_text(
        json.dumps(document | {"providerInstances": ENABLED_CLAUDE}), encoding="utf-8"
    )
    staged = tmp_path / "staged"
    install_runtime(staged, tmp_path / "t3.log")
    home = tmp_path / ".t3"
    bin_dir = fake_npx(tmp_path, f'cp -r "{staged}/runtime" "{home}/"')
    home.mkdir()
    result = run(home, gateway, "update", declared, bin_dir)
    assert result.returncode == 0, result.stderr
    assert "not installed; bootstrapping" in result.stdout
    assert (tmp_path / "npx.log").read_text(
        encoding="utf-8"
    ) == "-y t3@stable service install\n"
    assert (tmp_path / "t3.log").read_text(encoding="utf-8") == "service restart\n"
    assert at(live_settings(home), "storageCleanup", "worktreeAfterDays") == 30
    assert at(claude_config(home), "customModels") == GPT_ONLY


def test_bootstrap_stops_when_the_install_fails(
    tmp_path: Path, gateway: str, declared: Path
) -> None:
    home = tmp_path / ".t3"
    result = run(home, gateway, "update", declared, fake_npx(tmp_path, "exit 3"))
    assert result.returncode == 1
    assert not (home / "userdata" / "settings.json").exists()


def test_bootstrap_fails_when_the_install_leaves_no_runtime(
    tmp_path: Path, gateway: str, declared: Path
) -> None:
    home = tmp_path / ".t3"
    result = run(home, gateway, "update", declared, fake_npx(tmp_path, "exit 0"))
    assert result.returncode == 1
    assert at(live_settings(home), "storageCleanup", "worktreeAfterDays") == 30


def test_sync_before_install_is_a_no_op(
    tmp_path: Path, gateway: str, declared: Path
) -> None:
    result = run(tmp_path / ".t3", gateway, "sync", declared)
    assert result.returncode == 0
    assert "not installed" in result.stdout
    assert not (tmp_path / ".t3" / "userdata" / "settings.json").exists()


def test_sync_applies_settings_and_models_without_calling_t3(
    tmp_path: Path, gateway: str, declared: Path
) -> None:
    home = make_home(tmp_path, busy_status=None)
    result = run(home, gateway, "sync", declared)
    assert result.returncode == 0, result.stderr
    assert not (tmp_path / "t3.log").exists()

    live = live_settings(home)
    assert at(live, "uiOnly") == "kept"
    assert at(live, "storageCleanup", "worktreeAfterDays") == 30
    assert at(claude_config(home), "customModels") == GPT_ONLY


@pytest.mark.parametrize("command", ["sync", "update"])
@pytest.mark.parametrize("work", ["run", "background-task", "subagent"])
def test_active_claude_work_postpones_only_the_models(
    tmp_path: Path, gateway: str, declared: Path, command: str, work: str
) -> None:
    status = "running" if work == "run" else None
    home = make_home(tmp_path, busy_status=status, providers=KEPT_PROVIDERS)
    if work == "background-task":
        add_provider_thread(home)
    elif work == "subagent":
        add_subagent(home, "provider_native", "running")
    result = run(home, gateway, command, declared)
    assert result.returncode == 0, result.stderr
    assert "Claude works in 1 thread(s); postponing its models" in result.stdout
    assert claude_config(home) == KEPT_CONFIG
    assert at(live_settings(home), "storageCleanup", "worktreeAfterDays") == 30
    assert not (tmp_path / "t3.log").exists()


def test_sync_applies_postponed_models_once_claude_is_idle(
    tmp_path: Path, gateway: str, declared: Path
) -> None:
    home = make_home(tmp_path, busy_status="running", providers=KEPT_PROVIDERS)
    _ = run(home, gateway, "sync", declared)
    assert claude_config(home) == KEPT_CONFIG
    with (
        closing(sqlite3.connect(home / "userdata" / "statev2.sqlite")) as conn,
        conn,
    ):
        _ = conn.execute(
            "UPDATE orchestration_v2_projection_runs SET status = 'completed'"
        )
    result = run(home, gateway, "sync", declared)
    assert result.returncode == 0, result.stderr
    assert claude_config(home) == {"customModels": GPT_ONLY, "other": 1}


def test_work_in_another_provider_does_not_postpone_claude_models(
    tmp_path: Path, gateway: str, declared: Path
) -> None:
    home = make_home(tmp_path, busy_status="running", busy_provider="codex")
    add_provider_thread(home, provider="codex")
    result = run(home, gateway, "sync", declared)
    assert result.returncode == 0, result.stderr
    assert at(claude_config(home), "customModels") == GPT_ONLY


@pytest.mark.parametrize(
    ("payload", "deleted_at"),
    [
        pytest.param("{}", None, id="no-task-list"),
        pytest.param('{"pendingBackgroundTasks":[]}', None, id="no-tasks"),
        pytest.param("not json", None, id="invalid-payload"),
        pytest.param(
            '{"pendingBackgroundTasks":[{"taskId":"t"}]}',
            "2026-01-01T00:00:00Z",
            id="deleted-thread",
        ),
    ],
)
def test_update_ignores_threads_without_live_background_tasks(
    tmp_path: Path,
    gateway: str,
    declared: Path,
    payload: str,
    deleted_at: str | None,
) -> None:
    home = make_home(tmp_path, busy_status=None)
    add_provider_thread(home, payload, deleted_at=deleted_at)
    result = run(home, gateway, "update", declared)
    assert result.returncode == 0, result.stderr
    assert at(claude_config(home), "customModels") == GPT_ONLY
    assert (tmp_path / "t3.log").exists()


@pytest.mark.parametrize(
    ("origin", "status"),
    [("provider_native", "completed"), ("app_owned", "running")],
)
def test_sync_ignores_subagents_that_do_not_run_inside_claude(
    tmp_path: Path, gateway: str, declared: Path, origin: str, status: str
) -> None:
    home = make_home(tmp_path, busy_status=None)
    add_subagent(home, origin, status)
    result = run(home, gateway, "sync", declared)
    assert result.returncode == 0, result.stderr
    assert at(claude_config(home), "customModels") == GPT_ONLY


@pytest.mark.parametrize("missing", [True, False])
def test_sync_keeps_claude_models_when_busy_state_is_unreadable(
    tmp_path: Path, gateway: str, declared: Path, *, missing: bool
) -> None:
    home = make_home(tmp_path, busy_status=None, providers=KEPT_PROVIDERS)
    database = home / "userdata" / "statev2.sqlite"
    if missing:
        database.unlink()
    else:
        _ = database.write_bytes(b"not a database")
    result = run(home, gateway, "sync", declared)
    assert result.returncode == 0, result.stderr
    assert "cannot tell whether Claude works" in result.stdout
    assert claude_config(home) == KEPT_CONFIG
    assert at(live_settings(home), "storageCleanup", "worktreeAfterDays") == 30


def test_sync_twice_rewrites_nothing_the_second_time(
    tmp_path: Path, gateway: str, declared: Path
) -> None:
    home = make_home(tmp_path, busy_status=None)
    first = run(home, gateway, "sync", declared)
    second = run(home, gateway, "sync", declared)
    assert "applied settings" in first.stdout
    assert second.returncode == 0, second.stderr
    assert not second.stdout


@pytest.mark.parametrize("sources", [None, {}, {"cliproxy": {"url": "http://old"}}])
def test_sync_declares_the_gateway_quota_source(
    tmp_path: Path, declared: Path, sources: Json
) -> None:
    home = make_home(tmp_path, busy_status=None)
    target = home / "userdata" / "settings.json"
    document = obj(live_settings(home)) | {"usageLimitSources": sources}
    _ = target.write_text(json.dumps(document), encoding="utf-8")
    result = run(home, UNREACHABLE, "sync", declared)
    assert result.returncode == 0, result.stderr
    assert at(live_settings(home), "usageLimitSources") == {
        "cliproxy": {
            "kind": "cliproxy",
            "url": "http://127.0.0.1:1",
            "managementKey": "hub-key",
        }
    }


def test_sync_continues_without_a_readable_management_key(
    tmp_path: Path, declared: Path
) -> None:
    home = make_home(tmp_path, busy_status=None)
    declared.with_name("management-key").mkdir()
    result = run(home, UNREACHABLE, "sync", declared)
    assert result.returncode == 0, result.stderr
    assert "cannot read the management key" in result.stdout
    assert "usageLimitSources" not in obj(live_settings(home))


def test_sync_skips_the_quota_source_without_a_management_key(
    tmp_path: Path, declared: Path
) -> None:
    home = make_home(tmp_path, busy_status=None)
    _ = declared.with_name("client-settings.json").write_text("{}", encoding="utf-8")
    arguments = ["sync", "--settings", str(declared), "--gateway", UNREACHABLE]
    result = t3ctl(home, arguments)
    assert result.returncode == 0, result.stderr
    assert "usage limits" not in result.stdout
    assert "usageLimitSources" not in obj(live_settings(home))


def test_sync_leaves_a_quota_source_t3_has_redacted(
    tmp_path: Path, declared: Path
) -> None:
    home = make_home(tmp_path, busy_status=None)
    target = home / "userdata" / "settings.json"
    sources: Json = {
        "cliproxy": {
            "kind": "cliproxy",
            "url": "http://127.0.0.1:1",
            "managementKey": "redacted",
            "enabled": False,
        },
        "other": {"kind": "http", "url": "http://other"},
    }
    document = obj(live_settings(home)) | {"usageLimitSources": sources}
    _ = target.write_text(json.dumps(document), encoding="utf-8")
    result = run(home, UNREACHABLE, "sync", declared)
    assert result.returncode == 0, result.stderr
    assert at(live_settings(home), "usageLimitSources") == sources


@pytest.mark.parametrize("wrapped", [False, True])
def test_sync_applies_desktop_settings_and_preserves_device_preferences(
    tmp_path: Path, gateway: str, declared: Path, *, wrapped: bool
) -> None:
    home = make_home(tmp_path, busy_status=None)
    target = home / "userdata" / "client-settings.json"
    preferences: dict[str, Json] = {
        "followUpBehavior": "queue",
        "sendShortcut": "enter",
        "fontSizePrompt": 18,
    }
    document: dict[str, Json] = (
        {"settings": preferences, "version": 1} if wrapped else preferences
    )
    _ = target.write_text(json.dumps(document), encoding="utf-8")
    result = run(home, gateway, "sync", declared)
    assert result.returncode == 0, result.stderr
    saved = obj(cast("Json", json.loads(target.read_text(encoding="utf-8"))))
    client = obj(saved["settings"]) if wrapped else saved
    assert client == CLIENT_SETTINGS | {"sendShortcut": "enter", "fontSizePrompt": 18}
    if wrapped:
        assert saved["version"] == 1
    assert "followUpBehavior" not in obj(live_settings(home))
    assert not (tmp_path / "t3.log").exists()


@pytest.mark.parametrize("command", ["sync", "update"])
def test_commands_create_desktop_preferences_when_missing(
    tmp_path: Path, gateway: str, declared: Path, command: str
) -> None:
    home = make_home(tmp_path, busy_status=None)
    result = run(home, gateway, command, declared)
    assert result.returncode == 0, result.stderr
    target = home / "userdata" / "client-settings.json"
    assert json.loads(target.read_text(encoding="utf-8")) == CLIENT_SETTINGS


@pytest.mark.parametrize("content", ["not json", "[]", '{"settings":null}'])
def test_sync_preserves_invalid_desktop_preferences(
    tmp_path: Path, gateway: str, declared: Path, content: str
) -> None:
    home = make_home(tmp_path, busy_status=None)
    target = home / "userdata" / "client-settings.json"
    _ = target.write_text(content, encoding="utf-8")
    result = run(home, gateway, "sync", declared)
    assert result.returncode == 1
    assert str(target) in result.stderr
    assert "not a JSON object" in result.stderr
    assert target.read_text(encoding="utf-8") == content


def test_sync_rejects_invalid_client_declaration(
    tmp_path: Path, gateway: str, declared: Path
) -> None:
    home = make_home(tmp_path, busy_status=None)
    source = tmp_path / "client-settings.json"
    _ = source.write_text("[]", encoding="utf-8")
    result = run(home, gateway, "sync", declared)
    assert result.returncode == 1
    assert f"{source} is not a JSON object" in result.stderr
    assert not (home / "userdata" / "client-settings.json").exists()


def test_sync_rejects_a_declaration_that_is_not_an_object(
    tmp_path: Path, gateway: str
) -> None:
    home = make_home(tmp_path, busy_status=None)
    settings = tmp_path / "declared.json"
    _ = settings.write_text("[1]", encoding="utf-8")
    result = run(home, gateway, "sync", settings)
    assert result.returncode == 1
    assert f"{settings} is not a JSON object" in result.stderr


def test_sync_rejects_live_settings_that_are_not_an_object(
    tmp_path: Path, gateway: str, declared: Path
) -> None:
    home = make_home(tmp_path, busy_status=None)
    target = home / "userdata" / "settings.json"
    _ = target.write_text("not json", encoding="utf-8")
    result = run(home, gateway, "sync", declared)
    assert result.returncode == 1
    assert f"{target} is not a JSON object" in result.stderr
    assert target.read_text(encoding="utf-8") == "not json"


def test_sync_creates_settings_when_none_exist(
    tmp_path: Path, gateway: str, declared: Path
) -> None:
    home = make_home(tmp_path, busy_status=None)
    (home / "userdata" / "settings.json").unlink()
    result = run(home, gateway, "sync", declared)
    assert result.returncode == 0, result.stderr
    assert live_settings(home) == {
        "storageCleanup": {"worktreeOnMerge": True, "worktreeAfterDays": 30},
        "usageLimitSources": {
            "cliproxy": {
                "kind": "cliproxy",
                "url": gateway.removesuffix("/v1"),
                "managementKey": "hub-key",
            }
        },
    }


def test_sync_keeps_claude_config_and_replaces_only_its_models(
    tmp_path: Path, gateway: str, declared: Path
) -> None:
    providers: Json = {
        "claudeAgent": {
            "enabled": True,
            "config": {"binaryPath": "/x", "customModels": [{"slug": "old"}]},
        }
    }
    home = make_home(tmp_path, busy_status=None, providers=providers)
    result = run(home, gateway, "sync", declared)
    assert result.returncode == 0, result.stderr
    assert claude_config(home) == {"binaryPath": "/x", "customModels": GPT_ONLY}


def test_sync_leaves_matching_claude_models_alone(
    tmp_path: Path, gateway: str, declared: Path
) -> None:
    providers: Json = {
        "claudeAgent": {"enabled": True, "config": {"customModels": GPT_ONLY}}
    }
    home = make_home(tmp_path, busy_status=None, providers=providers)
    first = run(home, gateway, "sync", declared)
    second = run(home, gateway, "sync", declared)
    assert "Claude custom models" not in first.stdout
    assert not second.stdout
    assert claude_config(home) == {"customModels": GPT_ONLY}


@pytest.mark.parametrize(
    "providers",
    [
        pytest.param([], id="providers-not-an-object"),
        pytest.param({}, id="no-claude-instance"),
        pytest.param({"claudeAgent": "off"}, id="instance-not-an-object"),
        pytest.param({"claudeAgent": {"enabled": False}}, id="disabled"),
    ],
)
def test_sync_skips_claude_models_unless_the_instance_is_enabled(
    tmp_path: Path, gateway: str, declared: Path, providers: Json
) -> None:
    home = make_home(tmp_path, busy_status=None, providers=providers)
    result = run(home, gateway, "sync", declared)
    assert result.returncode == 0, result.stderr
    assert at(live_settings(home), "providerInstances") == providers
    assert "Claude" not in result.stdout


def test_sync_filters_and_shapes_the_gateway_catalog(
    tmp_path: Path, serve: Callable[[bytes, int], str], declared: Path
) -> None:
    catalog: Json = {
        "data": [
            "not-an-object",
            {"id": "claude-z", "display_name": "Z", "owned_by": "anthropic"},
            {"display_name": "no id"},
            {"id": "", "display_name": "empty id"},
            {"id": 7, "display_name": "numeric id"},
            {"id": "plain"},
            {"id": "blank-name", "display_name": ""},
            {"id": "named", "display_name": "Named", "owned_by": "openai"},
        ]
    }
    home = make_home(tmp_path, busy_status=None)
    result = run(home, serve(json.dumps(catalog).encode(), 200), "sync", declared)
    assert result.returncode == 0, result.stderr
    assert at(claude_config(home), "customModels") == [
        {"slug": "plain"},
        {"slug": "blank-name"},
        {"slug": "named", "name": "Named"},
    ]
    assert "Claude custom models -> 3 gateway models" in result.stdout


KEPT_CONFIG: Json = {"customModels": [{"slug": "kept", "name": "Kept"}], "other": 1}
KEPT_PROVIDERS: Json = {
    "claudeAgent": {"driver": "claudeAgent", "enabled": True, "config": KEPT_CONFIG}
}


@pytest.mark.parametrize(
    ("body", "status"),
    [
        pytest.param(b"not json", 200, id="invalid-json"),
        pytest.param(b"[]", 200, id="not-an-object"),
        pytest.param(b'{"data": {}}', 200, id="data-not-a-list"),
        pytest.param(b"{}", 500, id="http-error"),
    ],
)
def test_sync_keeps_claude_models_when_the_gateway_answers_badly(
    tmp_path: Path,
    serve: Callable[[bytes, int], str],
    declared: Path,
    body: bytes,
    status: int,
) -> None:
    home = make_home(tmp_path, busy_status=None, providers=KEPT_PROVIDERS)
    result = run(home, serve(body, status), "sync", declared)
    assert result.returncode == 0, result.stderr
    assert "gateway catalog unreachable" in result.stdout
    assert claude_config(home) == KEPT_CONFIG
    assert at(live_settings(home), "storageCleanup", "worktreeAfterDays") == 30


def test_sync_keeps_claude_models_when_the_gateway_is_down(
    tmp_path: Path, declared: Path
) -> None:
    home = make_home(tmp_path, busy_status=None, providers=KEPT_PROVIDERS)
    result = run(home, UNREACHABLE, "sync", declared)
    assert result.returncode == 0, result.stderr
    assert "gateway catalog unreachable; Claude models unchanged" in result.stdout
    assert claude_config(home) == KEPT_CONFIG


TOKEN = "secret-token"  # noqa: S105 - fake credential the output must not show
ISSUED = json.dumps({"sessionId": "session-1", "token": TOKEN})
ANSWER: Json = {"result": {"content": [], "isError": False}}


@dataclass
class FakeServer:
    """Replies of the local MCP endpoint, and the calls it received."""

    replies: dict[str, tuple[int, bytes]] = field(default_factory=dict)
    login_status: int = 200
    page_status: int = 200
    seen: list[dict[str, str | None]] = field(default_factory=list)

    def answer(self, message: dict[str, Json]) -> tuple[int, bytes]:
        if message["method"] == "initialize":
            return self.login_status, b'{"result": {}}'
        if message["method"] == "notifications/initialized":
            return 202, b""
        assert at(message, "params", "name") == "t3_environment_read"
        environment = at(message, "params", "arguments", "environmentId")
        default = (200, json.dumps(ANSWER).encode())
        return self.replies.get(str(environment), default)

    def called(self) -> list[str | None]:
        return [call["environment"] for call in self.seen if call["environment"]]


@pytest.fixture
def mcp() -> FakeServer:
    return FakeServer()


@pytest.fixture
def origin(mcp: FakeServer) -> Iterator[str]:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(mcp.page_status)
            self.send_header("content-length", "0")
            self.end_headers()

        def do_POST(self) -> None:
            assert self.path == "/mcp"
            body = self.rfile.read(int(self.headers["content-length"]))
            message = obj(cast("Json", json.loads(body)))
            arguments = obj(message.get("params") or {}).get("arguments")
            environment = obj(arguments or {}).get("environmentId")
            mcp.seen.append({
                "environment": str(environment) if environment else None,
                "authorization": self.headers["authorization"],
                "session": self.headers["mcp-session-id"],
            })
            status, reply = mcp.answer(message)
            self.send_response(status)
            self.send_header("mcp-session-id", "mcp-1")
            self.send_header("content-length", str(len(reply)))
            self.end_headers()
            _ = self.wfile.write(reply)

        @override
        def log_message(self, format: str, *args: object) -> None:
            pass

    with loopback_server(Handler) as server:
        yield f"http://127.0.0.1:{server.server_port}"


def linked_home(
    root: Path, origin: str | None, days: dict[str, int], *, issued: str = ISSUED
) -> Path:
    home = make_home(root, busy_status=None)
    _ = shell_script(
        home / "runtime" / "versions" / VERSION / "t3",
        f"""echo "$@" >> {root / "t3.log"}
[ "$3" = revoke ] || echo '{issued}'""",
    )
    if origin is not None:
        _ = (home / "userdata" / "server-runtime.json").write_text(
            json.dumps({"origin": origin}), encoding="utf-8"
        )
    now = datetime.now(UTC)
    with closing(sqlite3.connect(home / "userdata" / "statev2.sqlite")) as conn, conn:
        _ = conn.execute(
            "CREATE TABLE peer_environment_links (environment_id, label, expires_at)"
        )
        _ = conn.executemany(
            "INSERT INTO peer_environment_links VALUES (?, ?, ?)",
            [
                (f"id-{label}", label, (now + timedelta(days=left)).isoformat())
                for label, left in days.items()
            ],
        )
    return home


def t3_calls(root: Path) -> list[str]:
    log = root / "t3.log"
    return log.read_text(encoding="utf-8").splitlines() if log.exists() else []


ISSUE_CALL = (
    "auth session issue --json --ttl 5m --subject mcp-client "
    "--scope orchestration:read --label t3-links"
)
REVOKE_CALL = "auth session revoke session-1"


def test_links_calls_every_machine_once_and_revokes_the_session(
    tmp_path: Path, declared: Path, origin: str, mcp: FakeServer
) -> None:
    home = linked_home(tmp_path, origin, {"solna": 30, "zadar": 15})
    settings = (home / "userdata" / "settings.json").read_bytes()
    result = run(home, UNREACHABLE, "links", declared)
    assert result.returncode == 0, result.stdout + result.stderr
    assert mcp.called() == ["id-solna", "id-zadar"]
    assert {call["authorization"] for call in mcp.seen} == {f"Bearer {TOKEN}"}
    assert [call["session"] for call in mcp.seen] == [None, "mcp-1", "mcp-1", "mcp-1"]
    assert t3_calls(tmp_path) == [ISSUE_CALL, REVOKE_CALL]
    assert TOKEN not in result.stdout + result.stderr
    assert (home / "userdata" / "settings.json").read_bytes() == settings


def test_links_reads_the_last_event_of_a_stream(
    tmp_path: Path, declared: Path, origin: str, mcp: FakeServer
) -> None:
    progress = b'event: message\ndata: {"method": "notifications/progress"}\n\n'
    reply = b"event: message\ndata: " + json.dumps(ANSWER).encode() + b"\n\n"
    mcp.replies["id-solna"] = (200, progress + reply)
    home = linked_home(tmp_path, origin, {"solna": 30})
    result = run(home, UNREACHABLE, "links", declared)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "solna answered" in result.stdout


def test_links_continues_past_a_machine_that_does_not_answer(
    tmp_path: Path, declared: Path, origin: str, mcp: FakeServer
) -> None:
    mcp.replies["id-beirut"] = (
        200,
        b'{"result": {"isError": true, "content": [{"text": "may be revoked"}]}}',
    )
    home = linked_home(tmp_path, origin, {"beirut": 20, "solna": 30})
    result = run(home, UNREACHABLE, "links", declared)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "beirut did not answer" in result.stdout
    assert "may be revoked" in result.stdout
    assert mcp.called() == ["id-beirut", "id-solna"]


@pytest.mark.parametrize(
    "reply",
    [
        (200, b'{"error": {"code": -32602}}'),
        (200, b"[]"),
        (200, b""),
        (200, TOKEN.encode()),
        (500, TOKEN.encode()),
    ],
)
def test_links_fails_when_t3_rejects_one_call(
    tmp_path: Path,
    declared: Path,
    origin: str,
    mcp: FakeServer,
    reply: tuple[int, bytes],
) -> None:
    mcp.replies["id-beirut"] = reply
    home = linked_home(tmp_path, origin, {"beirut": 30, "solna": 30})
    result = run(home, UNREACHABLE, "links", declared)
    assert result.returncode == 1
    assert "T3 rejected the call to beirut" in result.stdout
    assert mcp.called() == ["id-beirut", "id-solna"]
    assert t3_calls(tmp_path)[-1] == REVOKE_CALL
    assert TOKEN not in result.stdout + result.stderr


@pytest.mark.parametrize("address", ["http://127.0.0.1:1", None])
def test_links_fails_when_the_server_never_answers(
    tmp_path: Path, declared: Path, address: str | None
) -> None:
    home = linked_home(tmp_path, address, {"solna": 30})
    result = run(home, UNREACHABLE, "links", declared)
    assert result.returncode == 1
    assert "the T3 server does not answer" in result.stdout
    assert not t3_calls(tmp_path)


def test_links_waits_for_a_server_that_is_starting(
    tmp_path: Path, declared: Path, origin: str, mcp: FakeServer
) -> None:
    mcp.page_status = 404
    home = linked_home(tmp_path, "http://127.0.0.1:1", {"solna": 30})
    late = home / "userdata" / "server-runtime.late"
    _ = late.write_text(json.dumps({"origin": origin}), encoding="utf-8")
    result = run(home, UNREACHABLE, "links", declared)
    assert result.returncode == 0, result.stdout + result.stderr
    assert mcp.called() == ["id-solna"]


def test_links_fails_and_revokes_when_the_server_refuses(
    tmp_path: Path, declared: Path, origin: str, mcp: FakeServer
) -> None:
    mcp.login_status = 401
    home = linked_home(tmp_path, origin, {"solna": 30})
    result = run(home, UNREACHABLE, "links", declared)
    assert result.returncode == 1
    assert "refused the link calls" in result.stdout
    assert t3_calls(tmp_path) == [ISSUE_CALL, REVOKE_CALL]
    assert TOKEN not in result.stdout + result.stderr


@pytest.mark.parametrize("days", [13, -1])
def test_links_fails_when_a_link_is_about_to_expire(
    tmp_path: Path, declared: Path, origin: str, days: int
) -> None:
    home = linked_home(tmp_path, origin, {"solna": 30, "zadar": days})
    result = run(home, UNREACHABLE, "links", declared)
    assert result.returncode == 1
    assert "the link to zadar ends" in result.stdout
    assert "the link to solna ends" not in result.stdout


@pytest.mark.parametrize("issued", ["not json", '{"sessionId": "session-1"}', "[]"])
def test_links_fails_without_a_session(
    tmp_path: Path, declared: Path, origin: str, mcp: FakeServer, issued: str
) -> None:
    home = linked_home(tmp_path, origin, {"solna": 30}, issued=issued)
    result = run(home, UNREACHABLE, "links", declared)
    assert result.returncode == 1
    assert "did not issue a session" in result.stdout
    assert not mcp.seen


def test_links_does_nothing_without_links(
    tmp_path: Path, declared: Path, origin: str, mcp: FakeServer
) -> None:
    home = linked_home(tmp_path, origin, {})
    result = run(home, UNREACHABLE, "links", declared)
    assert result.returncode == 0, result.stderr
    assert not t3_calls(tmp_path)
    assert not mcp.seen


def test_links_before_install_is_a_no_op(tmp_path: Path, declared: Path) -> None:
    result = run(tmp_path / ".t3", UNREACHABLE, "links", declared)
    assert result.returncode == 0, result.stderr
    assert "not installed" in result.stdout


def test_links_fails_when_the_links_are_unreadable(
    tmp_path: Path, declared: Path
) -> None:
    home = make_home(tmp_path, busy_status=None)
    result = run(home, UNREACHABLE, "links", declared)
    assert result.returncode == 1
    assert "cannot read the links" in result.stdout
