"""Exercise the switch hook with a real SQLite database and fake Launch Services."""

import os
import subprocess
import sys
from pathlib import Path

from conftest import shell_script

SCRIPT = Path(__file__).parents[1] / "cleanup.py"


def run(home: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - local test entry point
        [sys.executable, SCRIPT],
        env={
            **os.environ,
            "HOME": str(home),
            "LSREGISTER": str(home / "lsregister"),
        },
        text=True,
        capture_output=True,
        check=True,
    )


def test_only_missing_local_apps(tmp_path: Path) -> None:
    home = tmp_path.resolve()
    apps = home / "Applications"
    apps.mkdir()
    live = apps / "Live.app"
    live.mkdir()
    stale = apps / "Old Helper.app"
    cache = home / "Library/Caches/Update.app"
    link = apps / "link"
    link.symlink_to(home)
    broken = apps / "Broken.app"
    broken.symlink_to(stale)
    blocked = apps / "file"
    blocked.touch()
    paths = [
        live,
        stale,
        stale,
        cache,
        broken,
        blocked / "child.app",
        link / "External.app",
        apps / ".." / "External.app",
        Path("/Volumes/Offline/Disk.app"),
        apps / "file.txt",
    ]
    _ = (home / "dump").write_text(
        "other: /Applications/Ignore.app (0x1)\n"
        + "".join(f"path:     {path} (0x8df0)\n" for path in paths),
        encoding="utf-8",
    )
    _ = shell_script(
        home / "lsregister",
        """
case "$1" in
  -dump) cat "$HOME/dump" ;;
  -u) shift; printf '%s\\n' "$@" >> "$HOME/removed"; : > "$HOME/dump" ;;
  *) exit 1 ;;
esac
""",
    )
    result = run(home)
    assert "unregistered 2" in result.stdout
    assert not run(home).stdout
    assert (home / "removed").read_text(encoding="utf-8").splitlines() == [
        str(stale),
        str(cache),
    ]


def test_unavailable_services_do_not_block_switch(tmp_path: Path) -> None:
    result = run(tmp_path)
    assert "Launch Services unavailable" in result.stderr
