"""Behavior of cache-clean.py driven as a subprocess with a fake pgrep."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

from conftest import shell_script

SCRIPT = Path(__file__).parents[1] / "cache-clean.py"
LIB = Path(__file__).parents[5] / "lib"
OLD_MINUTES = 10081


def run_clean(
    home: Path,
    cache_subdir: str,
    path: str,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - the script under test, no shell
        [sys.executable, str(SCRIPT)],
        env={
            **os.environ,
            "HOME": str(home),
            "PGREP": f"{path}/pgrep",
            "CACHE_SUBDIR": cache_subdir,
            "PATH": path + ":" + os.environ["PATH"],
            "PYTHONPATH": str(LIB),
        },
        capture_output=True,
        text=True,
        check=False,
    )


def make_bin(tmp_path: Path, pgrep_body: str) -> str:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    _ = shell_script(bin_dir / "pgrep", pgrep_body)
    return str(bin_dir)


def test_exits_when_stremio_running(tmp_path: Path) -> None:
    path = make_bin(tmp_path, "exit 0")
    home = tmp_path / "home"
    cache = home / "cache"
    cache.mkdir(parents=True)
    stale = cache / "old"
    stale.mkdir()
    os.utime(stale, (0, 0))
    done = run_clean(home, "cache", path)
    assert done.returncode == 0, done.stderr
    assert stale.exists()


def test_exits_when_cache_missing(tmp_path: Path) -> None:
    path = make_bin(tmp_path, "exit 1")
    home = tmp_path / "home"
    home.mkdir()
    done = run_clean(home, "cache", path)
    assert done.returncode == 0, done.stderr


def test_removes_only_stale_entries(tmp_path: Path) -> None:
    path = make_bin(tmp_path, "exit 1")
    home = tmp_path / "home"
    cache = home / "cache"
    cache.mkdir(parents=True)
    now = time.time()
    stale_age = now - OLD_MINUTES * 60

    old_dir = cache / "old-dir"
    old_dir.mkdir()
    _ = (old_dir / "inner").write_text("x", encoding="utf-8")
    os.utime(old_dir, (stale_age, stale_age))
    os.utime(old_dir / "inner", (stale_age, stale_age))

    old_file = cache / "old-file"
    _ = old_file.write_text("x", encoding="utf-8")
    os.utime(old_file, (stale_age, stale_age))

    fresh_dir = cache / "fresh-dir"
    fresh_dir.mkdir()
    fresh_file = cache / "fresh-file"
    _ = fresh_file.write_text("x", encoding="utf-8")

    done = run_clean(home, "cache", path)
    assert done.returncode == 0, done.stderr
    assert not old_dir.exists()
    assert not old_file.exists()
    assert fresh_dir.exists()
    assert fresh_file.exists()


def test_removes_stale_symlink_without_following(tmp_path: Path) -> None:
    path = make_bin(tmp_path, "exit 1")
    home = tmp_path / "home"
    cache = home / "cache"
    cache.mkdir(parents=True)
    stale_age = time.time() - OLD_MINUTES * 60
    target = tmp_path / "target"
    target.mkdir()
    link = cache / "link"
    link.symlink_to(target)
    os.utime(link, (stale_age, stale_age), follow_symlinks=False)
    done = run_clean(home, "cache", path)
    assert done.returncode == 0, done.stderr
    assert not link.exists()
    assert target.exists()
