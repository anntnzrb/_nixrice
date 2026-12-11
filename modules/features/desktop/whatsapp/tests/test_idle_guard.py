"""Behavior of the WhatsApp idle guard."""

from __future__ import annotations

import contextlib
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, cast

if TYPE_CHECKING:
    from collections.abc import Generator

    import pytest

from conftest import load_module, shell_script


class Guard(Protocol):
    """The parts of idle-guard.py these tests call."""

    def main(self, argv: list[str] | None = None) -> int: ...

    def pause(self, seconds: float) -> None: ...


SCRIPT = Path(__file__).parents[1] / "idle-guard.py"
module = load_module("idle_guard", SCRIPT)

# The module was just executed from idle-guard.py, which defines these functions.
guard = cast("Guard", cast("object", module))

APP = "/Applications/WhatsApp.app"

HEADER = """\
2026-12-11 12:07:43 -0500
Assertion status system-wide:
   BackgroundTask                 0
   PreventUserIdleSystemSleep     1

Listed by owning process:
"""

WINDOWSERVER = (
    "   pid 627(WindowServer): [0x00090fae00098b32] 00:06:09 UserIsActive"
    ' named: "com.apple.iohideventsystem.queue.tickle"  \n'
    "\tCreated for PID: gone. \n"
)

COREAUDIO_SPEAKER = (
    "   pid 43311(coreaudiod): [0x0008e72d0001a3d3] 03:23:26"
    " PreventUserIdleSystemSleep"
    ' named: "com.apple.audio.BuiltInSpeakerDevice.context.preventuseridlesleep"  \n'
    "\tCreated for PID: 32772. \n"
)


def block(pid: int, duration: str, kind: str, name: str) -> str:
    return (
        f"   pid {pid}(WhatsApp): [0x000908e500018ab9] {duration} {kind}"
        f' named: "{name}"  \n'
    )


def fakes(
    tmp_path: Path,
    *,
    pids: list[int],
    assertions: str = "",
    hid_ns: int | None = None,
    lid: str | None = None,
) -> dict[str, str]:
    """Write pgrep/pmset/ioreg stand-ins into tmp_path.

    Returns:
        The module constants to patch, executable name to path.
    """
    pgrep = "\n".join(f"echo {pid}" for pid in pids) or "exit 1"
    _ = shell_script(tmp_path / "pgrep", pgrep)

    assertions_file = tmp_path / "assertions"
    _ = assertions_file.write_text(assertions, encoding="utf-8")
    _ = shell_script(tmp_path / "pmset", f"cat {assertions_file}")

    hid_text = '    | | |   "Other" = 1\n'
    if hid_ns is not None:
        hid_text += f'    | | |   "HIDIdleTime" = {hid_ns}\n'
    hid_file = tmp_path / "hid"
    _ = hid_file.write_text(hid_text, encoding="utf-8")
    lid_text = '      "Other" = No\n'
    if lid is not None:
        lid_text += f'      "AppleClamshellState" = {lid}\n'
    lid_file = tmp_path / "lid"
    _ = lid_file.write_text(lid_text, encoding="utf-8")
    _ = shell_script(
        tmp_path / "ioreg",
        f'if [ "$1" = "-c" ]; then cat {hid_file}; else cat {lid_file}; fi',
    )
    return {
        "PGREP": str(tmp_path / "pgrep"),
        "PMSET": str(tmp_path / "pmset"),
        "IOREG": str(tmp_path / "ioreg"),
    }


def install(
    monkeypatch: pytest.MonkeyPatch, paths: dict[str, str], *, instant: bool = True
) -> None:
    """Point the guard at the fake executables and freeze the grace sleep."""
    for name, path in paths.items():
        monkeypatch.setattr(module, name, path)

    def pause(_seconds: float) -> None:
        pass

    if instant:
        monkeypatch.setattr(module, "pause", pause)


def child(code: str) -> subprocess.Popen[bytes]:
    return subprocess.Popen(  # noqa: S603 - fixed argv
        [sys.executable, "-c", code],
    )


def reap(proc: subprocess.Popen[bytes], timeout: float = 5) -> None:
    deadline = time.monotonic() + timeout
    while proc.poll() is None and time.monotonic() < deadline:
        time.sleep(0.01)


@contextmanager
def spawn(code: str) -> Generator[subprocess.Popen[bytes]]:
    """Run a Python child process, killing it when the block exits.

    Yields:
        The running process.
    """
    proc = child(code)
    try:
        yield proc
    finally:
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        _ = proc.wait()


SLEEPER = "import time; time.sleep(60)"
TERM_IGNORER = (
    "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)"
)


def test_no_whatsapp_pids_exits_quietly(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    install(monkeypatch, fakes(tmp_path, pids=[]))
    assert guard.main([APP, "600", "10"]) == 0
    assert not capsys.readouterr().out


def test_in_call_exits_without_killing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with spawn(SLEEPER) as proc:
        assertions = (
            HEADER
            + (
                "   pid 43311(coreaudiod): [0x0008e72d0001a3d3] 00:23:26"
                " PreventUserIdleSystemSleep"
                ' named: "com.apple.audio.BuiltInSpeakerDevice"  \n'
                f"\tCreated for PID: {proc.pid}. \n"
            )
            + block(proc.pid, "01:00:00", "PreventUserIdleSystemSleep", "WhatsApp")
        )
        install(monkeypatch, fakes(tmp_path, pids=[proc.pid], assertions=assertions))
        assert guard.main([APP, "600", "10"]) == 0
        assert proc.poll() is None
        assert not capsys.readouterr().out


def test_idle_below_threshold_exits(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with spawn(SLEEPER) as proc:
        assertions = HEADER + block(
            proc.pid, "01:00:00", "PreventUserIdleSystemSleep", "WhatsApp"
        )
        install(
            monkeypatch,
            fakes(
                tmp_path,
                pids=[proc.pid],
                assertions=assertions,
                hid_ns=5_000_000_000,
            ),
        )
        assert guard.main([APP, "600", "10"]) == 0
        assert proc.poll() is None
        assert not capsys.readouterr().out


def test_missing_hid_idle_counts_as_zero(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    with spawn(SLEEPER) as proc:
        assertions = HEADER + block(
            proc.pid, "01:00:00", "PreventUserIdleSystemSleep", "WhatsApp"
        )
        install(monkeypatch, fakes(tmp_path, pids=[proc.pid], assertions=assertions))
        assert guard.main([APP, "600", "10"]) == 0
        assert proc.poll() is None


def test_lid_closed_lowers_threshold(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with spawn(SLEEPER) as proc:
        assertions = HEADER + block(
            proc.pid, "00:01:05", "PreventUserIdleSystemSleep", "WhatsApp"
        )
        install(
            monkeypatch,
            fakes(
                tmp_path,
                pids=[proc.pid],
                assertions=assertions,
                hid_ns=70_000_000_000,
                lid="Yes",
            ),
        )
        assert guard.main([APP, "600", "0"]) == 0
        out = capsys.readouterr().out
        assert f"sent SIGTERM to WhatsApp pids={proc.pid} :" in out
        assert 'holding PreventUserIdleSystemSleep "WhatsApp"' in out
        assert "for over 60s while user idle 70s" in out


def test_short_assertion_ignored(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    with spawn(SLEEPER) as proc:
        assertions = HEADER + block(
            proc.pid, "00:01:05", "PreventUserIdleSystemSleep", "WhatsApp"
        )
        install(
            monkeypatch,
            fakes(
                tmp_path,
                pids=[proc.pid],
                assertions=assertions,
                hid_ns=700_000_000_000,
                lid="No",
            ),
        )
        assert guard.main([APP, "600", "0"]) == 0
        assert proc.poll() is None


def test_non_sleep_assertion_type_ignored(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    with spawn(SLEEPER) as proc:
        assertions = HEADER + block(
            proc.pid, "01:00:00", "PreventUserIdleDisplaySleep", "WhatsApp"
        )
        install(
            monkeypatch,
            fakes(
                tmp_path,
                pids=[proc.pid],
                assertions=assertions,
                hid_ns=700_000_000_000,
            ),
        )
        assert guard.main([APP, "600", "0"]) == 0
        assert proc.poll() is None


def test_blocker_owned_by_us_terms_then_kills_survivor(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with spawn(SLEEPER) as polite, spawn(TERM_IGNORER) as stubborn:
        assertions = (
            HEADER
            + block(
                stubborn.pid,
                "01:00:00",
                "PreventUserIdleSystemSleep",
                "WhatsApp voice call",
            )
            + WINDOWSERVER
            + COREAUDIO_SPEAKER
        )
        install(
            monkeypatch,
            fakes(
                tmp_path,
                pids=[polite.pid, stubborn.pid],
                assertions=assertions,
                hid_ns=700_000_000_000,
                lid="No",
            ),
            instant=False,
        )

        def reap_pause(_seconds: float) -> None:
            reap(polite)

        monkeypatch.setattr(module, "pause", reap_pause)
        assert guard.main([APP, "600", "10"]) == 0
        out = capsys.readouterr().out
        assert f"sent SIGTERM to WhatsApp pids={polite.pid} {stubborn.pid} :" in out
        assert f"sent SIGKILL to WhatsApp pid={stubborn.pid} after 10s" in out
        assert f"sent SIGKILL to WhatsApp pid={polite.pid}" not in out
        reap(stubborn)
        assert stubborn.poll() is not None
        assert polite.poll() is not None


def test_camera_captured_attributed_via_created_for(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with spawn(SLEEPER) as proc:
        assertions = (
            HEADER
            + (
                "   pid 555(applecamerad): [0x000908e500018ab9] 00:20:00"
                " PreventUserIdleSystemSleep"
                ' named: "cameracaptured com.apple.cmio"  \n'
                "\tCreated for PID: 99999. \n"
                f"\tCreated for PID: {proc.pid}. \n"
            )
            + WINDOWSERVER
        )
        install(
            monkeypatch,
            fakes(
                tmp_path,
                pids=[proc.pid],
                assertions=assertions,
                hid_ns=700_000_000_000,
            ),
        )
        assert guard.main([APP, "600", "0"]) == 0
        out = capsys.readouterr().out
        assert f"sent SIGTERM to WhatsApp pids={proc.pid} :" in out
        assert '"cameracaptured com.apple.cmio"' in out


def test_pause_waits() -> None:
    guard.pause(0)
