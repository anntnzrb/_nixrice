"""Refresh disposable upstream source checkouts under a root directory."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import liberion

GIT = shutil.which("git") or "git"
SSH_COMMAND = (
    "ssh -o BatchMode=yes -o ConnectTimeout=15"
    " -o ServerAliveInterval=15 -o ServerAliveCountMax=8"
)
FETCH_FLAGS = (
    "-c",
    "http.lowSpeedLimit=1000",
    "-c",
    "http.lowSpeedTime=120",
    "fetch",
    "--quiet",
    "--depth=1",
    "--no-tags",
    "--no-filter",
    "--refmap=",
    "--no-recurse-submodules",
    "--no-auto-maintenance",
    "origin",
    "HEAD",
)
PARTIAL_CONFIG = (
    "^remote\\..*\\.(promisor|partialclonefilter)$|^extensions\\.partialclone$"
)
ATTEMPTS = 2


class FetchError(Exception):
    """One step of a repository update exited nonzero."""

    def __init__(self, status: int) -> None:
        """Record the exit status that failed the update."""
        super().__init__(status)
        self.status: int = status


def base_env() -> dict[str, str]:
    """Build the environment every Git child process runs with.

    Returns:
        The current environment plus the Git behavior overrides.
    """
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_LFS_SKIP_SMUDGE"] = "1"
    env["GIT_SSH_COMMAND"] = SSH_COMMAND
    env["GIT_CONFIG_COUNT"] = "1"
    env["GIT_CONFIG_KEY_0"] = "pack.threads"
    env["GIT_CONFIG_VALUE_0"] = "1"
    return env


def git_raw(
    repo: Path,
    *args: str,
    input_text: str | None = None,
    timeout: float | None = None,
    extra_env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run one Git command in repo, returning the completed process.

    Returns:
        The completed process; a timed-out command reports exit 124.
    """
    env = base_env()
    if extra_env is not None:
        env.update(extra_env)
    try:
        return subprocess.run(  # noqa: S603 - argv is a fixed git invocation
            [GIT, *args],
            cwd=repo,
            env=env,
            input=input_text,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess([GIT, *args], 124, "", "timeout")


def git(
    repo: Path,
    *args: str,
    input_text: str | None = None,
    timeout: float | None = None,
    extra_env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run one Git command in repo, raising FetchError unless it exits zero.

    Raises:
        FetchError: The command exited nonzero.

    Returns:
        The completed process.
    """
    proc = git_raw(
        repo, *args, input_text=input_text, timeout=timeout, extra_env=extra_env
    )
    if proc.returncode != 0:
        raise FetchError(proc.returncode)
    return proc


def fetch(repo: Path) -> None:
    """Fetch the default branch tip, retrying once after a delay.

    Raises:
        FetchError: Both attempts failed.
    """
    timeout = float(os.environ.get("VENDORED_FETCH_TIMEOUT", "300"))
    delay = os.environ.get("VENDORED_RETRY_DELAY", "10")
    proc = subprocess.CompletedProcess([GIT], 1, "", "")
    for attempt in range(1, ATTEMPTS + 1):
        proc = git_raw(repo, *FETCH_FLAGS, timeout=timeout)
        if proc.returncode == 0:
            return
        if attempt < ATTEMPTS:
            message = (
                f"vendored-update: fetch failed for {repo}"
                f" (exit {proc.returncode}); retrying in {delay} seconds"
            )
            print(message, file=sys.stderr, flush=True)
            time.sleep(float(delay))
    raise FetchError(proc.returncode)


def disable_sparse(repo: Path) -> None:
    """Disable sparse checkout when enabled, tolerating an unset key.

    Raises:
        FetchError: The config read failed for another reason.
    """
    sparse = git_raw(repo, "config", "--bool", "--get", "core.sparseCheckout")
    if sparse.returncode == 0:
        if sparse.stdout.strip() == "true":
            _ = git(repo, "sparse-checkout", "disable")
    elif sparse.returncode != 1:
        raise FetchError(sparse.returncode)


def drop_partial_clone(repo: Path) -> None:
    """Delete promisor markers and partial-clone config keys.

    Raises:
        FetchError: The config read failed for another reason.
    """
    pack = repo / ".git" / "objects" / "pack"
    # Promisor packs keep unreachable objects; HEAD must be complete before
    # removing these markers.
    for promisor in pack.glob("*.promisor"):
        promisor.unlink()
    config = git_raw(
        repo, "config", "--local", "--name-only", "--get-regexp", PARTIAL_CONFIG
    )
    if config.returncode == 0:
        for key in config.stdout.splitlines():
            _ = git(repo, "config", "--local", "--unset-all", key)
    elif config.returncode != 1:
        raise FetchError(config.returncode)


def update(repo: Path) -> None:
    """Reset one checkout onto its upstream tip and collect all garbage.

    Raises:
        FetchError: Any step exited nonzero, or .git is a symlink.
    """
    git_dir = repo / ".git"
    if git_dir.is_symlink():
        print(
            f"vendored-update: refusing external Git directory: {repo}",
            file=sys.stderr,
            flush=True,
        )
        raise FetchError(1)
    for lock in git_dir.glob("*.lock"):
        lock.unlink()
    for tmp in (git_dir / "objects" / "pack").glob("tmp_*"):
        tmp.unlink()
    _ = git(repo, "remote", "get-url", "origin")
    fetch(repo)
    _ = git(repo, "checkout", "--quiet", "--detach", "--force", "FETCH_HEAD")
    disable_sparse(repo)
    _ = git(repo, "clean", "-ffdx", "--quiet")
    refs = git(repo, "for-each-ref", "--format=delete %(refname)")
    _ = git(repo, "update-ref", "--no-deref", "--stdin", input_text=refs.stdout)
    _ = git(repo, "update-ref", "--no-deref", "-d", "ORIG_HEAD")
    _ = git(repo, "reflog", "expire", "--expire=now", "--all")
    _ = git(
        repo,
        "rev-list",
        "--objects",
        "--missing=error",
        "HEAD",
        extra_env={"GIT_NO_LAZY_FETCH": "1"},
    )
    drop_partial_clone(repo)
    _ = git(repo, "repack", "-ad", "--quiet")
    _ = git(repo, "prune", "--expire=now")


def update_repo(repo: Path) -> bool:
    """Update one checkout, reporting failure instead of raising it.

    Returns:
        Whether the checkout was updated.
    """
    try:
        update(repo)
    except FetchError as failed:
        print(
            f"vendored-update: failed {repo} (exit {failed.status})",
            file=sys.stderr,
            flush=True,
        )
        return False
    print(f"vendored-update: updated {repo}", flush=True)
    return True


def find_repos(root: Path) -> list[Path]:
    """List directories beneath root holding a .git entry, pruned at repos.

    Returns:
        Every repository root, innermost nesting excluded.
    """
    repos: list[Path] = []
    for dirpath, dirnames, _files in os.walk(root):
        if ".git" in dirnames:
            repos.append(Path(dirpath))
            dirnames.clear()
    return repos


def main(argv: list[str] | None = None) -> int:
    """Update every vendored checkout beneath the root in parallel.

    Returns:
        The process exit status: nonzero when any checkout failed.
    """
    args = sys.argv[1:] if argv is None else argv
    if not args:
        print("usage: vendored-update ROOT", file=sys.stderr)
        return 1
    root = Path(args[0])
    cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    root.mkdir(parents=True, exist_ok=True)
    cache.mkdir(parents=True, exist_ok=True)
    with liberion.file_lock(cache / "vendored-update.lock", wait=False) as held:
        if not held:
            print("vendored-update: another update is running", flush=True)
            return 0
        repos = find_repos(root)
        updated = 0
        failed = 0
        with ThreadPoolExecutor(max_workers=2) as pool:
            for ok in pool.map(update_repo, repos):
                if ok:
                    updated += 1
                else:
                    failed += 1
    print(f"vendored-update: summary: {updated} updated, {failed} failed", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
