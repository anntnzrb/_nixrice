"""Exercise the switch hook with a real SQLite database and fake Launch Services."""

import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

from conftest import shell_script

SCRIPT = Path(__file__).parents[1] / "cleanup.py"


def run(home: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - local test entry point
        [sys.executable, SCRIPT, *args],
        env={
            **os.environ,
            "HOME": str(home),
            "PYTHONPATH": str(SCRIPT.parents[4] / "lib"),
            "AUDIT_PENDING": str(home / "pending"),
            "LSREGISTER": str(home / "lsregister"),
            "TCC_DATABASE": str(home / "TCC.db"),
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
    database = home / "TCC.db"
    with closing(sqlite3.connect(database)) as db, db:
        _ = db.execute(
            "CREATE TABLE access(service TEXT, client TEXT, client_type INT)"
        )
        _ = db.executemany(
            "INSERT INTO access VALUES (?, ?, ?)",
            [
                ("Accessibility", str(stale), 1),
                ("Disk", str(live), 1),
                ("Bundle", "so.stencil.tern", 0),
                ("Relative", "relative", 1),
            ],
        )
    before = database.read_bytes()
    result = run(home)
    assert "unregistered 2" in result.stdout
    assert len(result.stderr.splitlines()) == 1
    assert "Accessibility" in result.stderr
    assert str(stale) in result.stderr
    assert not run(home).stdout
    assert (home / "removed").read_text(encoding="utf-8").splitlines() == [
        str(stale),
        str(cache),
    ]
    assert database.read_bytes() == before


def test_unavailable_services_do_not_block_switch(tmp_path: Path) -> None:
    result = run(tmp_path)
    assert "Launch Services unavailable" in result.stderr
    assert "privacy audit unavailable" in result.stderr
    assert not (tmp_path / "TCC.db").exists()


def test_defer_never_opens_tcc_and_only_success_clears_pending(tmp_path: Path) -> None:
    _ = shell_script(tmp_path / "lsregister", 'echo "$1" >> "$HOME/calls"')
    deferred = run(tmp_path, "--defer-audit")
    assert not deferred.stderr
    assert not (tmp_path / "TCC.db").exists()
    pending = tmp_path / "pending"
    assert pending.is_file()
    assert not run(tmp_path, "--audit-only").stderr
    assert pending.is_file()
    with closing(sqlite3.connect(tmp_path / "TCC.db")) as db, db:
        assert "no such table" in run(tmp_path, "--audit-only").stderr
        assert pending.is_file()
        _ = db.execute(
            "CREATE TABLE access(service TEXT, client TEXT, client_type INT)"
        )
        _ = db.execute(
            "INSERT INTO access VALUES ('Disk', ?, 1)", (str(tmp_path / "gone"),)
        )
    retried = run(tmp_path, "--audit-only")
    assert "gone" in retried.stderr
    assert "Launch Services" not in retried.stderr
    assert not pending.exists()
    assert (tmp_path / "calls").read_text(encoding="utf-8") == "-dump\n"
