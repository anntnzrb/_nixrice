"""Behavior of the in-place log trimmer."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / "logs.py"


def _run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - fixed argv
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        check=False,
        env=dict(os.environ),
    )


def test_oversized_log_is_trimmed_in_place_to_line_boundary(tmp_path: Path) -> None:
    """The tail survives on the same inode, starting at a line start."""
    log = tmp_path / "paseo.log"
    lines = [f"line {i}\n".encode() for i in range(200)]
    _ = log.write_bytes(b"".join(lines))
    inode_before = log.stat().st_ino

    result = _run_cli(str(tmp_path), "--max-bytes", "100", "--keep-bytes", "200")

    assert result.returncode == 0
    data = log.read_bytes()
    assert log.stat().st_ino == inode_before
    assert len(data) <= 200
    assert data.startswith(b"line "), "the partial first line is dropped"
    assert data.endswith(b"line 199\n")
    assert "logs: trimmed paseo.log" in result.stdout
    assert " -> " in result.stdout


def test_trim_keeps_an_append_writers_fd_working(tmp_path: Path) -> None:
    """A writer holding an O_APPEND fd appends after the kept tail, no gap."""
    log = tmp_path / "t3-service.log"
    _ = log.write_bytes(b"old line\n" * 100)
    writer = os.open(log, os.O_WRONLY | os.O_APPEND)
    try:
        result = _run_cli(str(tmp_path), "--max-bytes", "100", "--keep-bytes", "200")
        assert result.returncode == 0
        _ = os.write(writer, b"appended after trim\n")
    finally:
        os.close(writer)
    data = log.read_bytes()
    assert data.endswith(b"appended after trim\n")
    assert b"\x00" not in data, "no NUL gap between kept tail and the append"


def test_small_log_and_non_log_files_are_untouched(tmp_path: Path) -> None:
    """Files under the maximum and non-`.log` names are never candidates."""
    small = tmp_path / "small.log"
    other = tmp_path / "big.txt"
    _ = small.write_bytes(b"tiny\n")
    _ = other.write_bytes(b"x\n" * 1000)
    result = _run_cli(str(tmp_path), "--max-bytes", "1000", "--keep-bytes", "100")
    assert result.returncode == 0
    assert not result.stdout
    assert small.read_bytes() == b"tiny\n"
    assert len(other.read_bytes()) == 2000


def test_symlinked_logs_are_skipped(tmp_path: Path) -> None:
    """A symlink is never trimmed, whatever size its target is."""
    target = tmp_path / "elsewhere" / "real.log"
    target.parent.mkdir()
    _ = target.write_bytes(b"line\n" * 100)
    link = tmp_path / "link.log"
    link.symlink_to(target)
    result = _run_cli(str(tmp_path), "--max-bytes", "10", "--keep-bytes", "10")
    assert result.returncode == 0
    assert "link.log" not in result.stdout
    assert len(target.read_bytes()) == 500


def test_subdirectories_are_skipped(tmp_path: Path) -> None:
    """Only regular files directly in the directory are candidates."""
    nested = tmp_path / "deep.log"
    nested.mkdir()
    result = _run_cli(str(tmp_path), "--max-bytes", "10", "--keep-bytes", "10")
    assert result.returncode == 0
    assert nested.is_dir()


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores file permissions")
def test_unreadable_log_is_reported_and_skipped(tmp_path: Path) -> None:
    """An unreadable oversized log is reported and never fatal."""
    locked = tmp_path / "locked.log"
    _ = locked.write_bytes(b"line\n" * 100)
    locked.chmod(0)
    try:
        result = _run_cli(str(tmp_path), "--max-bytes", "10", "--keep-bytes", "10")
    finally:
        locked.chmod(0o644)
    assert result.returncode == 0
    assert "logs: locked.log: cannot trim" in result.stdout
    assert len(locked.read_bytes()) == 500


def test_tail_without_a_newline_trims_to_empty(tmp_path: Path) -> None:
    """A tail with no line boundary keeps nothing rather than a partial line."""
    log = tmp_path / "binaryish.log"
    _ = log.write_bytes(b"x" * 500)
    result = _run_cli(str(tmp_path), "--max-bytes", "10", "--keep-bytes", "100")
    assert result.returncode == 0
    assert log.read_bytes() == b""
    assert "trimmed binaryish.log 500 -> 0" in result.stdout


def test_keep_bytes_covering_the_whole_file_drops_only_the_first_line(
    tmp_path: Path,
) -> None:
    """When the seek lands at zero the first line is still partial-dropped."""
    log = tmp_path / "whole.log"
    _ = log.write_bytes(b"first\nsecond\nthird\n")
    result = _run_cli(str(tmp_path), "--max-bytes", "5", "--keep-bytes", "1000")
    assert result.returncode == 0
    assert log.read_bytes() == b"second\nthird\n"


def test_unlistable_directory_is_reported_and_not_fatal(tmp_path: Path) -> None:
    """A directory that cannot be listed is reported and skipped."""
    missing = tmp_path / "absent"
    result = _run_cli(str(missing), "--max-bytes", "10", "--keep-bytes", "10")
    assert result.returncode == 0
    assert "logs:" in result.stdout
    assert "cannot list" in result.stdout
