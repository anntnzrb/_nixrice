"""Behavior of git-checkout.py driven with real git against local repositories."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).parents[1] / "git-checkout.py"
LIB = Path(__file__).parents[1] / "lib"


RUNNER = """
import os, runpy, sys
real_execv = os.execv
def execv(path, argv):
    try:
        import coverage
    except ImportError:
        coverage = None
    cov = coverage.Coverage.current() if coverage else None
    if cov is not None:
        cov.stop()
        cov.save()
    real_execv(path, argv)
os.execv = execv
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""


def git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - fixed argv prefix
        ["git", "-C", str(cwd), *args],  # noqa: S607 - git from PATH
        capture_output=True,
        text=True,
        check=False,
    )


def make_repo(tmp_path: Path, branch: str = "main") -> Path:
    remote = tmp_path / "remote"
    remote.mkdir(parents=True)
    assert git(remote, "init", "--initial-branch", branch).returncode == 0
    assert git(remote, "config", "user.email", "test@example.com").returncode == 0
    assert git(remote, "config", "user.name", "Test").returncode == 0
    _ = (remote / "file").write_text("one\n", encoding="utf-8")
    assert git(remote, "add", ".").returncode == 0
    assert git(remote, "commit", "-m", "one").returncode == 0
    return remote


def commit(remote: Path, content: str) -> None:
    _ = (remote / "file").write_text(content, encoding="utf-8")
    _ = git(remote, "add", ".")
    _ = git(remote, "commit", "-m", content)


def run_checkout(
    repository: Path,
    destination: Path,
    branch: str = "main",
    update: str | None = None,
) -> subprocess.CompletedProcess[str]:
    argv = [
        sys.executable,
        "-c",
        RUNNER,
        str(SCRIPT),
        str(repository),
        str(destination),
        branch,
    ]
    if update is not None:
        argv.append(update)
    return subprocess.run(  # noqa: S603 - the script under test, no shell
        argv,
        env={**os.environ, "PYTHONPATH": str(LIB)},
        capture_output=True,
        text=True,
        check=False,
    )


def test_clones_into_destination(tmp_path: Path) -> None:
    remote = make_repo(tmp_path)
    destination = tmp_path / "deep" / "checkout"
    done = run_checkout(remote, destination)
    assert done.returncode == 0, done.stderr
    assert (destination / ".git").is_dir()
    assert (destination / "file").read_text(encoding="utf-8") == "one\n"


def test_fast_forwards_clean_checkout(tmp_path: Path) -> None:
    remote = make_repo(tmp_path)
    destination = tmp_path / "checkout"
    assert run_checkout(remote, destination).returncode == 0
    commit(remote, "two\n")
    done = run_checkout(remote, destination)
    assert done.returncode == 0, done.stderr
    assert (destination / "file").read_text(encoding="utf-8") == "two\n"


def test_refuses_symlink_destination(tmp_path: Path) -> None:
    remote = make_repo(tmp_path)
    real = tmp_path / "real"
    real.mkdir()
    destination = tmp_path / "checkout"
    destination.symlink_to(real)
    done = run_checkout(remote, destination)
    assert done.returncode == 1
    assert "not an owned Git checkout" in done.stderr


def test_refuses_non_git_destination(tmp_path: Path) -> None:
    remote = make_repo(tmp_path)
    destination = tmp_path / "checkout"
    destination.mkdir()
    done = run_checkout(remote, destination)
    assert done.returncode == 1
    assert "not an owned Git checkout" in done.stderr


def test_refuses_origin_mismatch(tmp_path: Path) -> None:
    remote = make_repo(tmp_path)
    other = make_repo(tmp_path / "elsewhere")
    destination = tmp_path / "checkout"
    assert run_checkout(remote, destination).returncode == 0
    done = run_checkout(other, destination)
    assert done.returncode == 1
    assert "unexpected origin" in done.stderr


def test_skips_detached_head(tmp_path: Path) -> None:
    remote = make_repo(tmp_path)
    destination = tmp_path / "checkout"
    assert run_checkout(remote, destination).returncode == 0
    head = git(destination, "rev-parse", "HEAD").stdout.strip()
    assert git(destination, "checkout", head).returncode == 0
    commit(remote, "two\n")
    done = run_checkout(remote, destination)
    assert done.returncode == 0, done.stderr
    assert (destination / "file").read_text(encoding="utf-8") == "one\n"


def test_skips_other_working_branch(tmp_path: Path) -> None:
    remote = make_repo(tmp_path)
    destination = tmp_path / "checkout"
    assert run_checkout(remote, destination).returncode == 0
    assert git(destination, "checkout", "-b", "work").returncode == 0
    commit(remote, "two\n")
    done = run_checkout(remote, destination)
    assert done.returncode == 0, done.stderr
    assert "working branch; skipping update" in done.stdout
    assert (destination / "file").read_text(encoding="utf-8") == "one\n"


def test_skips_local_changes(tmp_path: Path) -> None:
    remote = make_repo(tmp_path)
    destination = tmp_path / "checkout"
    assert run_checkout(remote, destination).returncode == 0
    _ = (destination / "dirty").write_text("untracked\n", encoding="utf-8")
    commit(remote, "two\n")
    done = run_checkout(remote, destination)
    assert done.returncode == 0, done.stderr
    assert "local changes; skipping update" in done.stdout
    assert (destination / "file").read_text(encoding="utf-8") == "one\n"


def test_execs_update_when_given(tmp_path: Path) -> None:
    remote = make_repo(tmp_path)
    destination = tmp_path / "checkout"
    marker = tmp_path / "marker"
    update = tmp_path / "update.sh"
    _ = update.write_text(
        f'#!/bin/sh\nprintf \'%s\\n\' "$1" >> "{marker}"\n', encoding="utf-8"
    )
    update.chmod(0o755)
    done = run_checkout(remote, destination, update=str(update))
    assert done.returncode == 0, done.stderr
    assert marker.read_text(encoding="utf-8").strip() == str(destination)


def test_execs_update_for_existing_checkout(tmp_path: Path) -> None:
    remote = make_repo(tmp_path)
    destination = tmp_path / "checkout"
    assert run_checkout(remote, destination).returncode == 0
    marker = tmp_path / "marker"
    update = tmp_path / "update.sh"
    _ = update.write_text(
        f'#!/bin/sh\nprintf \'%s\\n\' "$1" >> "{marker}"\n', encoding="utf-8"
    )
    update.chmod(0o755)
    done = run_checkout(remote, destination, update=str(update))
    assert done.returncode == 0, done.stderr
    assert marker.read_text(encoding="utf-8").strip() == str(destination)


def test_refuses_when_destination_appears_during_clone(tmp_path: Path) -> None:
    # Simulate: pre-create destination after clone would be racy; test the
    # post-clone refusal by making clone slow is impractical, so instead verify
    # a concurrent appearance via a git wrapper that creates it during clone.
    remote = make_repo(tmp_path)
    destination = tmp_path / "checkout"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    wrapper = bin_dir / "git"
    real_git = shutil.which("git")
    assert real_git is not None
    script = (
        "#!/bin/sh\n"
        f'if [ "$1" = clone ]; then mkdir -p "{destination}"; fi\n'
        f'exec "{real_git}" "$@"\n'
    )
    _ = wrapper.write_text(script, encoding="utf-8")
    wrapper.chmod(0o755)
    done = subprocess.run(  # noqa: S603 - the script under test, no shell
        [sys.executable, str(SCRIPT), str(remote), str(destination), "main"],
        env={
            **os.environ,
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "PYTHONPATH": str(LIB),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 1
    assert "destination appeared during clone" in done.stderr
    assert not (tmp_path / ".git-clone").exists() or not list(
        tmp_path.glob(".git-clone.*")
    )


def test_clone_failure_propagates_and_cleans_up(tmp_path: Path) -> None:
    destination = tmp_path / "checkout"
    done = run_checkout(tmp_path / "not-a-repo", destination)
    assert done.returncode != 0
    assert not destination.exists()
    assert not list(tmp_path.glob(".git-clone.*"))


def test_fetch_failure_propagates(tmp_path: Path) -> None:
    remote = make_repo(tmp_path)
    destination = tmp_path / "checkout"
    assert run_checkout(remote, destination).returncode == 0
    # Removing the remote's refs makes the fetch fail for a clean checkout.
    for ref in (remote / ".git" / "refs" / "heads").iterdir():
        ref.unlink()
    done = run_checkout(remote, destination)
    assert done.returncode != 0
