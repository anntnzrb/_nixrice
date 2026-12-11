"""Behavior of merge-settings through its command line, against temporary files."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).parents[1] / "merge_settings.py"

DECLARED = {"daemon": {"relay": {"enabled": False}}, "nested": {"a": 1, "b": 2}}


def write(path: Path, data: object) -> Path:
    _ = path.write_text(json.dumps(data), encoding="utf-8")
    return path


def run(
    tmp_path: Path,
    declared: Path,
    target: Path,
    wrapper: Path | None = None,
    into_key: str | None = None,
) -> subprocess.CompletedProcess[str]:
    argv = [
        sys.executable,
        str(SCRIPT),
        "--declared",
        str(declared),
        "--target",
        str(target),
    ]
    if into_key is not None:
        argv += ["--into-key", into_key]
    if wrapper is not None:
        argv += ["--reload", f"{wrapper} daemon reload"]
    return subprocess.run(  # noqa: S603 - argv built from fixed paths
        argv,
        env={
            **os.environ,
            "HOME": str(tmp_path),
            "PYTHONPATH": str(Path(__file__).parents[1]),
        },
        capture_output=True,
        text=True,
        check=False,
    )


def fake_wrapper(tmp_path: Path, log: Path, status: int = 0) -> Path:
    wrapper = tmp_path / "paseo"
    _ = wrapper.write_text(f'#!/bin/sh\necho "$@" >> {log}\nexit {status}\n')
    wrapper.chmod(0o755)
    return wrapper


def test_creates_missing_target(tmp_path: Path) -> None:
    declared = write(tmp_path / "declared.json", DECLARED)
    target = tmp_path / "home" / ".paseo" / "config.json"
    result = run(tmp_path, declared, target)
    assert result.returncode == 0, result.stderr
    assert json.loads(target.read_text(encoding="utf-8")) == DECLARED
    assert "applied settings" in result.stdout


def test_merge_preserves_unmanaged_keys(tmp_path: Path) -> None:
    live = {
        "version": 1,
        "daemon": {"listen": "127.0.0.1:6767", "relay": {"enabled": True, "x": 1}},
        "nested": {"a": 9, "keep": True},
    }
    declared = write(tmp_path / "declared.json", DECLARED)
    target = write(tmp_path / "config.json", live)
    result = run(tmp_path, declared, target)
    assert result.returncode == 0, result.stderr
    assert json.loads(target.read_text(encoding="utf-8")) == {
        "version": 1,
        "daemon": {"listen": "127.0.0.1:6767", "relay": {"enabled": False, "x": 1}},
        "nested": {"a": 1, "b": 2, "keep": True},
    }


def test_arrays_replace_wholesale(tmp_path: Path) -> None:
    declared = write(tmp_path / "declared.json", {"origins": ["https://a"]})
    target = write(tmp_path / "config.json", {"origins": ["https://b", "https://c"]})
    result = run(tmp_path, declared, target)
    assert result.returncode == 0, result.stderr
    assert json.loads(target.read_text(encoding="utf-8")) == {"origins": ["https://a"]}


def test_unchanged_writes_nothing(tmp_path: Path) -> None:
    declared = write(tmp_path / "declared.json", DECLARED)
    target = write(tmp_path / "config.json", {**DECLARED, "version": 1})
    before = target.read_bytes()
    result = run(tmp_path, declared, target)
    assert result.returncode == 0, result.stderr
    assert target.read_bytes() == before
    assert "applied settings" not in result.stdout


def test_corrupt_target_fails(tmp_path: Path) -> None:
    declared = write(tmp_path / "declared.json", DECLARED)
    target = tmp_path / "config.json"
    _ = target.write_text("{not json", encoding="utf-8")
    result = run(tmp_path, declared, target)
    assert result.returncode != 0
    assert "is not a JSON object" in (result.stdout + result.stderr)


def test_non_object_target_fails(tmp_path: Path) -> None:
    declared = write(tmp_path / "declared.json", DECLARED)
    target = write(tmp_path / "config.json", [1, 2])
    result = run(tmp_path, declared, target)
    assert result.returncode != 0
    assert "is not a JSON object" in (result.stdout + result.stderr)


def test_bad_declared_fails(tmp_path: Path) -> None:
    declared = tmp_path / "declared.json"
    _ = declared.write_text("{not json", encoding="utf-8")
    target = write(tmp_path / "config.json", {})
    result = run(tmp_path, declared, target)
    assert result.returncode != 0
    assert "is not a JSON object" in (result.stdout + result.stderr)


def test_reload_invoked_on_change(tmp_path: Path) -> None:
    log = tmp_path / "calls.log"
    wrapper = fake_wrapper(tmp_path, log)
    declared = write(tmp_path / "declared.json", DECLARED)
    target = tmp_path / "config.json"
    result = run(tmp_path, declared, target, wrapper)
    assert result.returncode == 0, result.stderr
    assert log.read_text(encoding="utf-8").strip() == "daemon reload"


def test_reload_failure_tolerated(tmp_path: Path) -> None:
    log = tmp_path / "calls.log"
    wrapper = fake_wrapper(tmp_path, log, status=1)
    declared = write(tmp_path / "declared.json", DECLARED)
    target = tmp_path / "config.json"
    result = run(tmp_path, declared, target, wrapper)
    assert result.returncode == 0, result.stderr
    assert "reload failed" in result.stdout


def test_reload_skipped_when_unchanged(tmp_path: Path) -> None:
    log = tmp_path / "calls.log"
    wrapper = fake_wrapper(tmp_path, log)
    declared = write(tmp_path / "declared.json", DECLARED)
    target = write(tmp_path / "config.json", DECLARED)
    result = run(tmp_path, declared, target, wrapper)
    assert result.returncode == 0, result.stderr
    assert not log.exists()


def test_missing_wrapper_tolerated(tmp_path: Path) -> None:
    declared = write(tmp_path / "declared.json", DECLARED)
    target = tmp_path / "config.json"
    result = run(tmp_path, declared, target, tmp_path / "no-such-wrapper")
    assert result.returncode == 0, result.stderr
    assert json.loads(target.read_text(encoding="utf-8")) == DECLARED


def test_into_key_merges_inside_wrapped_document(tmp_path: Path) -> None:
    declared = write(tmp_path / "declared.json", {"followUpBehavior": "steer"})
    target = write(
        tmp_path / "config.json",
        {"version": 1, "settings": {"fontSize": 18, "followUpBehavior": "queue"}},
    )
    result = run(tmp_path, declared, target, into_key="settings")
    assert result.returncode == 0, result.stderr
    assert json.loads(target.read_text(encoding="utf-8")) == {
        "version": 1,
        "settings": {"fontSize": 18, "followUpBehavior": "steer"},
    }


def test_into_key_merges_at_root_when_key_absent(tmp_path: Path) -> None:
    declared = write(tmp_path / "declared.json", {"followUpBehavior": "steer"})
    target = write(tmp_path / "config.json", {"fontSize": 18})
    result = run(tmp_path, declared, target, into_key="settings")
    assert result.returncode == 0, result.stderr
    assert json.loads(target.read_text(encoding="utf-8")) == {
        "fontSize": 18,
        "followUpBehavior": "steer",
    }


def test_into_key_rejects_non_object_value(tmp_path: Path) -> None:
    declared = write(tmp_path / "declared.json", {"followUpBehavior": "steer"})
    target = write(tmp_path / "config.json", {"settings": None})
    before = target.read_bytes()
    result = run(tmp_path, declared, target, into_key="settings")
    assert result.returncode != 0
    assert "settings is not a JSON object" in (result.stdout + result.stderr)
    assert target.read_bytes() == before
