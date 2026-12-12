"""Behavior of tern-fleet through its entry point, against a fake `tern`."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import final

import liberion
import pytest

from conftest import json_obj, shell_script

SCRIPT = Path(__file__).parents[1] / "fleet.py"
LIB = Path(__file__).parents[5] / "lib"
VERSION = "tern 1.0.0 (abc1234)"
SAVED = "annt@zadar.example\tzadar\nnot a host line\n"
FAKE_TERN = """
d=$(dirname "$0")
case "$1" in
--version)
  [ -f "$d/version-fails" ] && { echo "no version" >&2; exit 1; }
  cat "$d/version" ;;
remote)
  case "$2" in
  hosts)
    [ -f "$d/hosts-fails" ] && { echo "no hosts" >&2; exit 1; }
    cat "$d/hosts" ;;
  *)
    echo "$2 $3" >> "$d/calls"
    [ "$3" = slow ] && exec sleep 5
    if grep -qx "$3" "$d/fail" 2>/dev/null; then echo "$3 unreachable" >&2; exit 1; fi
    [ "$3" = quiet ] || echo "$3 is current" ;;
  esac ;;
esac
"""


@final
class Fleet:
    """A fake Tern, its fleet and the job's state directory."""

    def __init__(self, root: Path) -> None:
        self.bin = root / "bin"
        self.bin.mkdir()
        self.state = root / "state"
        _ = shell_script(self.bin / "tern", FAKE_TERN)
        _ = (self.bin / "version").write_text(VERSION + "\n", encoding="utf-8")
        _ = (self.bin / "hosts").write_text(SAVED, encoding="utf-8")

    @property
    def state_file(self) -> Path:
        return self.state / "tern-fleet" / "state.json"

    def seed(self, data: dict[str, object]) -> None:
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        _ = self.state_file.write_text(json.dumps(data), encoding="utf-8")

    def calls(self) -> list[str]:
        calls = self.bin / "calls"
        return calls.read_text(encoding="utf-8").splitlines() if calls.exists() else []

    def saved_state(self) -> dict[str, object]:
        return dict(
            json_obj(liberion.parse_json(self.state_file.read_text(encoding="utf-8")))
        )

    def run(
        self, hosts: str = "zadar", *, tern: str = "tern"
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(  # noqa: S603 - argv built from fixed paths
            [sys.executable, str(SCRIPT)],
            capture_output=True,
            text=True,
            check=False,
            env={
                **os.environ,
                "PYTHONPATH": str(LIB),
                "TERN": str(self.bin / tern),
                "TERN_DOMAIN": "example",
                "TERN_FLEET": hosts,
                "TERN_SOAK": "86400",
                "TERN_TIMEOUT": "1",
                "XDG_STATE_HOME": str(self.state),
            },
        )


@pytest.fixture
def fleet(tmp_path: Path) -> Fleet:
    return Fleet(tmp_path)


def test_sets_up_unsaved_hosts_and_waits_for_the_soak(fleet: Fleet) -> None:
    result = fleet.run("zadar solna quiet")

    assert result.returncode == 0, result.stdout
    assert fleet.calls() == ["setup solna", "setup quiet"]
    assert "solna: solna is current" in result.stdout
    assert "quiet: setup done" in result.stdout
    state = fleet.saved_state()
    assert state["version"] == VERSION
    assert state["updated"] == {"solna": VERSION, "quiet": VERSION}


def test_updates_saved_hosts_once_the_version_has_soaked(fleet: Fleet) -> None:
    fleet.seed({"version": VERSION, "since": 0, "updated": {"zadar": 5}})

    assert fleet.run().returncode == 0
    assert fleet.run().returncode == 0
    assert fleet.calls() == ["update zadar"]
    assert fleet.saved_state()["since"] == 0


@pytest.mark.parametrize(
    "state",
    [
        {"version": "tern 0.9.0 (0000000)", "since": 0, "updated": {}},
        {"version": VERSION, "since": "yesterday", "updated": {}},
    ],
    ids=["new-version", "unreadable-state"],
)
def test_restarts_the_soak(fleet: Fleet, state: dict[str, object]) -> None:
    fleet.seed(state)

    assert fleet.run().returncode == 0
    assert fleet.calls() == []
    since = fleet.saved_state()["since"]
    assert isinstance(since, float)
    assert since > 0


def test_reports_a_failed_host_and_retries_it(fleet: Fleet) -> None:
    fleet.seed({"version": VERSION, "since": 0, "updated": {}})
    _ = (fleet.bin / "fail").write_text("zadar\n", encoding="utf-8")

    first = fleet.run()
    second = fleet.run()

    assert first.returncode == second.returncode == 1
    assert "zadar: update failed: zadar unreachable" in first.stdout
    assert fleet.calls() == ["update zadar", "update zadar"]
    assert fleet.saved_state()["updated"] == {}


@pytest.mark.parametrize("marker", ["version-fails", "hosts-fails"])
def test_fails_when_tern_does(fleet: Fleet, marker: str) -> None:
    _ = (fleet.bin / marker).touch()

    result = fleet.run()

    assert result.returncode == 1
    assert "tern failed: no" in result.stdout
    assert fleet.calls() == []
    assert not fleet.state_file.exists()


def test_skips_while_another_run_holds_the_lock(fleet: Fleet) -> None:
    with liberion.file_lock(fleet.state / "tern-fleet" / "lock") as held:
        assert held
        result = fleet.run()

    assert result.returncode == 0
    assert "another run holds the lock" in result.stdout
    assert fleet.calls() == []


def test_keeps_finished_hosts_when_a_later_one_hangs(fleet: Fleet) -> None:
    result = fleet.run("solna slow")

    assert result.returncode == 1
    assert "slow: setup failed:" in result.stdout
    assert "timed out" in result.stdout
    assert fleet.saved_state()["updated"] == {"solna": VERSION}


def test_fails_without_a_tern_binary(fleet: Fleet) -> None:
    result = fleet.run(tern="missing")

    assert result.returncode == 1
    assert "tern failed:" in result.stdout
    assert "No such file" in result.stdout


LEFT_FLEET = (
    "annt@zadar.example\tzadar\n"
    "annt@old.example:8376\told\n"
    "annt@phone.elsewhere\tphone\n"
    "annt@01abcdef\tpocket\n"
)


def test_forgets_hosts_that_left_the_fleet(fleet: Fleet) -> None:
    _ = (fleet.bin / "hosts").write_text(LEFT_FLEET, encoding="utf-8")
    fleet.seed({"version": VERSION, "since": time.time(), "updated": {"old": VERSION}})

    result = fleet.run()

    assert result.returncode == 0, result.stdout
    assert fleet.calls() == ["forget annt@old.example:8376"]
    assert fleet.saved_state()["updated"] == {}


def test_reports_a_failed_forget(fleet: Fleet) -> None:
    _ = (fleet.bin / "hosts").write_text(LEFT_FLEET, encoding="utf-8")
    _ = (fleet.bin / "fail").write_text("annt@old.example:8376\n", encoding="utf-8")

    result = fleet.run()

    assert result.returncode == 1
    assert "old: forget failed: annt@old.example:8376 unreachable" in result.stdout
