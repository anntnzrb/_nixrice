"""Behavior of reconcile.py driven as a subprocess with a fake tailscale."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import cast

import pytest

from conftest import shell_script

SCRIPT = Path(__file__).parents[1] / "reconcile.py"
LIB = Path(__file__).parents[5] / "lib"

type Json = str | int | float | bool | list[Json] | dict[str, Json] | None
type Setup = tuple[Path, Path, Path, str]


def entry(port: int, mode: str = "serve") -> str:
    return json.dumps({
        "port": port,
        "stop": ["tailscale", mode, f"--https={port}", "off"],
    })


def run_reconcile(
    state: Path, manifest: Path, path: str, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - the script under test, no shell
        [sys.executable, str(SCRIPT), str(state), str(manifest)],
        env={
            **os.environ,
            **(env or {}),
            "PATH": path,
            "PYTHONPATH": str(LIB),
        },
        capture_output=True,
        text=True,
        check=False,
    )


def write_manifest(manifest: Path, *entries: str) -> None:
    _ = manifest.write_text(
        "[" + ",".join(entries) + "]" if entries else "[]", encoding="utf-8"
    )


def ports(state: Path) -> list[Json]:
    data = cast("Json", json.loads(state.read_text(encoding="utf-8")))
    assert isinstance(data, list)
    result: list[Json] = []
    for item in data:
        assert isinstance(item, dict)
        result.append(item["port"])
    return result


@pytest.fixture
def setup(tmp_path: Path) -> Setup:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    calls = tmp_path / "calls"
    fake = (
        f'printf \'%s\\n\' "$*" >> "{calls}"\n'
        'if [ "${FAIL_PORT:-}" = "${2#--https=}" ]; then\n'
        "    echo 'fake: tailscaled unavailable' >&2\n"
        "    exit 1\n"
        "fi"
    )
    _ = shell_script(bin_dir / "tailscale", fake)
    state = tmp_path / "state"
    manifest = tmp_path / "manifest"
    path = f"{bin_dir}:{os.environ['PATH']}"
    return state, manifest, calls, path


def test_full_lifecycle(setup: Setup) -> None:
    state, manifest, calls, path = setup

    # First activation: records 443; no cleanup of unknown/manual ports.
    write_manifest(manifest, entry(443))
    done = run_reconcile(state, manifest, path)
    assert done.returncode == 0, done.stderr
    assert not calls.exists()

    # Unchanged: no tailscale calls.
    done = run_reconcile(state, manifest, path)
    assert done.returncode == 0, done.stderr
    assert not calls.exists()

    # Changed 443 -> 8443.
    write_manifest(manifest, entry(8443, "funnel"))
    done = run_reconcile(state, manifest, path)
    assert done.returncode == 0, done.stderr
    assert calls.read_text(encoding="utf-8").strip() == "serve --https=443 off"
    assert ports(state) == [8443]
    assert "tailscale: removing owned listener 443" in done.stderr

    # Failed removal: ownership retained for retry.
    _ = calls.write_text("", encoding="utf-8")
    write_manifest(manifest)
    done = run_reconcile(state, manifest, path, env={"FAIL_PORT": "8443"})
    assert done.returncode == 0, done.stderr
    assert ports(state) == [8443]
    assert "keeping listener ownership to retry on the next switch" in done.stderr

    # Removed: ownership now [].
    _ = calls.write_text("", encoding="utf-8")
    done = run_reconcile(state, manifest, path)
    assert done.returncode == 0, done.stderr
    assert calls.read_text(encoding="utf-8").strip() == "funnel --https=8443 off"
    assert json.loads(state.read_text(encoding="utf-8")) == []

    # Repeated empty activation: no tailscale calls.
    _ = calls.write_text("", encoding="utf-8")
    done = run_reconcile(state, manifest, path)
    assert done.returncode == 0, done.stderr
    assert not calls.read_text(encoding="utf-8").strip()


def test_rejects_non_list_manifest(tmp_path: Path, setup: Setup) -> None:
    _state, manifest, _calls, path = setup
    _ = manifest.write_text("{}", encoding="utf-8")
    done = run_reconcile(tmp_path / "state", manifest, path)
    assert done.returncode != 0


def test_rejects_malformed_stop_entry(setup: Setup) -> None:
    state, manifest, _calls, path = setup
    _ = state.write_text(
        json.dumps([{"port": 443, "stop": "tailscale off"}]), encoding="utf-8"
    )
    write_manifest(manifest)
    done = run_reconcile(state, manifest, path)
    assert done.returncode != 0
    assert "stop must be a list" in done.stderr
