"""Behavior of the vendored checkout updater against real local Git remotes."""

from __future__ import annotations

import fcntl
import os
import shutil
import subprocess
import sys
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, cast

import pytest

if TYPE_CHECKING:
    from collections.abc import Generator

from conftest import load_module, shell_script

SCRIPT = Path(__file__).parents[1] / "update.py"
update = load_module("vendored_update", SCRIPT)
GIT = shutil.which("git") or "git"
ONESHOT_TRANSPORT = """\
if test ! -f "$0.attempted"; then
    touch "$0.attempted"
    exit 1
fi
exec git-upload-pack "$@"
"""


def run_updater(
    *args: str, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    """Execute update.py as a subprocess like the packaged binary.

    Returns:
        The completed updater process.
    """
    env = dict(env) if env is not None else dict(os.environ)
    pythonpath = str(Path(__file__).parents[4] / "lib")
    env["PYTHONPATH"] = pythonpath + os.pathsep + env.get("PYTHONPATH", "")
    return subprocess.run(  # noqa: S603 - argv built from fixed paths
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )


def git(repo: Path, *args: str) -> str:
    """Run a Git command that must succeed, returning stdout stripped.

    Returns:
        Standard output with surrounding whitespace removed.
    """
    proc = subprocess.run(  # noqa: S603 - fixed git invocations
        [GIT, "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def clone(url: str, dest: Path, *args: str) -> None:
    """Clone a repository, failing the test when Git does."""
    _ = subprocess.run(  # noqa: S603 - fixed git invocations
        [GIT, "clone", "--quiet", *args, url, str(dest)],
        capture_output=True,
        text=True,
        check=True,
    )


def probe(repo: Path, *args: str) -> int:
    """Run a Git command expected to fail, returning its exit status.

    Returns:
        The process exit status.
    """
    proc = subprocess.run(  # noqa: S603 - fixed git invocations
        [GIT, "-C", str(repo), *args],
        capture_output=True,
        check=False,
    )
    return proc.returncode


def write(path: Path, content: str) -> None:
    """Write one text file with the test encoding."""
    _ = path.write_text(f"{content}\n", encoding="utf-8")


@dataclass(frozen=True)
class Remotes:
    """A source repository, its bare remote, and the commits that matter."""

    work: Path
    source: Path
    remote: str
    old_commit: str
    old_blob: str
    commit: str


def commit_all(repo: Path, message: str) -> str:
    """Stage everything in repo and commit it.

    Returns:
        The new commit object name.
    """
    _ = git(repo, "add", ".")
    _ = git(repo, "commit", "--quiet", "-m", message)
    return git(repo, "rev-parse", "HEAD")


@pytest.fixture
def remotes(tmp_path: Path) -> Remotes:
    """Build the source and bare remote repositories the scenarios share.

    Returns:
        The populated remote fixture.
    """
    work = tmp_path / "remotes"
    work.mkdir()
    source = work / "source"
    _ = subprocess.run(  # noqa: S603 - fixed git invocations
        [GIT, "init", "--quiet", "--initial-branch=main", str(source)],
        check=True,
    )
    _ = git(source, "config", "user.name", "Test")
    _ = git(source, "config", "user.email", "test@example.invalid")
    write(source / "source.txt", "old")
    write(source / "removed.txt", "removed")
    write(source / ".gitignore", "ignored")
    (source / "library").mkdir()
    write(source / "library" / "reference.txt", "source")
    _ = commit_all(source, "old")
    old_commit = git(source, "rev-parse", "HEAD")
    old_blob = git(source, "rev-parse", "HEAD:removed.txt")
    _ = git(source, "tag", "old")
    _ = git(source, "branch", "legacy")
    remote = work / "remote.git"
    clone(str(source), remote, "--bare")
    _ = git(remote, "config", "uploadpack.allowFilter", "true")
    _ = git(source, "remote", "add", "origin", f"file://{remote}")
    return Remotes(work, source, f"file://{remote}", old_commit, old_blob, old_commit)


def refresh_tip(remotes: Remotes) -> None:
    """Point the fixture at the source repository's current HEAD."""
    tip = git(remotes.source, "rev-parse", "HEAD")
    object.__setattr__(  # noqa: PLC2801 - the fixture dataclass is frozen
        remotes, "commit", tip
    )


def advance(
    remotes: Remotes, message: str = "current", content: str = "current"
) -> None:
    """Publish a new tip that rewrites source.txt and drops removed.txt."""
    write(remotes.source / "source.txt", content)
    (remotes.source / "removed.txt").unlink(missing_ok=True)
    _ = commit_all(remotes.source, message)
    _ = git(remotes.source, "push", "--quiet", "origin", "HEAD")
    refresh_tip(remotes)


def assert_current(repo: Path, remotes: Remotes, content: str = "current") -> None:
    """Assert the checkout matches the tip with all garbage collected."""
    tree = (repo / "source.txt").read_text(encoding="utf-8")
    assert tree.strip() == content
    assert not (repo / "removed.txt").exists()
    assert git(repo, "rev-parse", "HEAD") == remotes.commit
    assert git(repo, "rev-list", "--count", "HEAD") == "1"
    assert not git(repo, "for-each-ref")
    assert not git(repo, "reflog", "--all")
    objects = ((remotes.old_commit, "commit"), (remotes.old_blob, "blob"))
    for object_id, label in objects:
        assert probe(repo, "cat-file", "-e", object_id) != 0, (
            f"old {label} still stored"
        )
    reachable = git(repo, "rev-list", "--objects", "--no-object-names", "HEAD")
    stored = git(repo, "cat-file", "--batch-all-objects", "--batch-check=%(objectname)")
    assert sorted(reachable.splitlines()) == sorted(stored.splitlines())


@contextmanager
def lock_held(cache: Path) -> Generator[None]:
    """Hold the updater lock for the duration of the block.

    Yields:
        Nothing; the lock is held for the with body.
    """
    cache.mkdir(parents=True, exist_ok=True)
    lock = (cache / "vendored-update.lock").open("w")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        yield
    finally:
        lock.close()


@dataclass
class Checkout:
    """One vendored checkout scenario rooted in a temporary tree."""

    root: Path
    cache: Path
    normal: Path
    partial: Path
    sparse: Path


@pytest.fixture
def checkouts(tmp_path: Path, remotes: Remotes) -> Checkout:
    """Clone the normal, partial, and sparse checkouts under a vendored root.

    Returns:
        The checkout fixture.
    """
    root = tmp_path / "root"
    cache = tmp_path / "cache"
    normal = root / "github.com" / "owner" / "nested namespace" / "normal repo"
    partial = root / "flat-partial"
    sparse = root / "github.com" / "owner" / "sparse"
    normal.parent.mkdir(parents=True)
    clone(remotes.remote, normal)
    clone(remotes.remote, partial, "--depth=1", "--filter=blob:none", "--no-tags")
    clone(
        remotes.remote,
        sparse,
        "--depth=1",
        "--filter=blob:none",
        "--sparse",
        "--no-tags",
    )
    assert not (sparse / "library" / "reference.txt").exists()
    pack = partial / ".git" / "objects" / "pack"
    assert list(pack.glob("*.promisor")), "partial clone starts with promisor packs"
    _ = git(normal, "config", "user.name", "Test")
    _ = git(normal, "config", "user.email", "test@example.invalid")
    write(normal / "source.txt", "stash")
    _ = git(normal, "stash", "push", "--quiet")
    write(normal / "source.txt", "dirty")
    write(normal / "ignored", "junk")
    write(normal / "untracked", "junk")
    _ = subprocess.run(  # noqa: S603 - fixed git invocations
        [GIT, "init", "--quiet", str(normal / "nested-repo")], check=True
    )
    return Checkout(root, cache, normal, partial, sparse)


def run_root(
    checkouts: Checkout,
    *extra: str,
    extra_env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run the updater on the fixture root with an isolated cache.

    Returns:
        The completed updater process.
    """
    env = dict(os.environ)
    env["XDG_CACHE_HOME"] = str(checkouts.cache)
    env["VENDORED_RETRY_DELAY"] = "0"
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    _ = env.pop("GIT_CONFIG_GLOBAL", None)
    if extra_env is not None:
        env.update(extra_env)
    return run_updater(str(checkouts.root), *extra, env=env)


def test_update_refreshes_every_checkout_and_collects_garbage(
    checkouts: Checkout, remotes: Remotes
) -> None:
    """Normal, partial, and sparse clones all land on the new tip, once gc'd."""
    advance(remotes)
    proc = run_root(checkouts)
    assert proc.returncode == 0, proc.stderr
    for repo in (checkouts.normal, checkouts.partial, checkouts.sparse):
        assert_current(repo, remotes)
    content = (checkouts.sparse / "library" / "reference.txt").read_text(
        encoding="utf-8"
    )
    assert content.strip() == "source", "sparse checkout regains the full tree"
    assert not (checkouts.normal / "ignored").exists()
    assert not (checkouts.normal / "untracked").exists()
    assert not (checkouts.normal / "nested-repo").exists()
    pack = checkouts.partial / ".git" / "objects" / "pack"
    assert not list(pack.glob("*.promisor")), "promisor markers are deleted"
    assert probe(checkouts.partial, "config", "--get", "remote.origin.promisor")
    # A second run over clean checkouts is a no-op that still succeeds.
    proc = run_root(checkouts)
    assert proc.returncode == 0, proc.stderr
    for repo in (checkouts.normal, checkouts.partial, checkouts.sparse):
        assert_current(repo, remotes)


def test_update_follows_a_replaced_default_branch(
    checkouts: Checkout, remotes: Remotes
) -> None:
    """An orphan replacement branch still refreshes clones of the old history."""
    advance(remotes)
    assert run_root(checkouts).returncode == 0
    _ = git(remotes.source, "checkout", "--quiet", "--orphan", "replacement")
    _ = git(remotes.source, "rm", "--quiet", "-rf", ".")
    write(remotes.source / "source.txt", "current")
    _ = commit_all(remotes.source, "replacement")
    _ = git(remotes.source, "push", "--quiet", "origin", "replacement:replacement")
    remote = Path(remotes.remote.removeprefix("file://"))
    _ = git(remote, "symbolic-ref", "HEAD", "refs/heads/replacement")
    refresh_tip(remotes)
    proc = run_root(checkouts)
    assert proc.returncode == 0, proc.stderr
    assert_current(checkouts.normal, remotes)
    assert_current(checkouts.partial, remotes)


def test_concurrent_update_is_a_noop(checkouts: Checkout, remotes: Remotes) -> None:
    """A second updater exits zero without touching dirty checkouts."""
    advance(remotes)
    write(checkouts.normal / "source.txt", "dirty")
    with lock_held(checkouts.cache):
        proc = run_root(checkouts)
    assert proc.returncode == 0
    assert "another update is running" in proc.stdout
    content = (checkouts.normal / "source.txt").read_text(encoding="utf-8")
    assert content.strip() == "dirty", "the locked run never touched the checkout"


def test_stale_locks_and_partial_pack_files_are_removed(
    checkouts: Checkout, remotes: Remotes
) -> None:
    """Interrupted fetch leftovers never block the next update."""
    advance(remotes)
    assert run_root(checkouts).returncode == 0
    stale = checkouts.root / "stale"
    clone(remotes.remote, stale, "--depth=1", "--no-tags")
    write(remotes.source / "stale.txt", "stale")
    _ = commit_all(remotes.source, "stale")
    _ = git(remotes.source, "push", "--quiet", "origin", "HEAD")
    refresh_tip(remotes)
    (stale / ".git" / "shallow.lock").touch()
    (stale / ".git" / "objects" / "pack" / "tmp_pack_partial").touch()
    proc = run_root(checkouts)
    assert proc.returncode == 0, proc.stderr
    assert not (stale / ".git" / "shallow.lock").exists()
    assert not (stale / ".git" / "objects" / "pack" / "tmp_pack_partial").exists()
    assert_current(stale, remotes)
    assert_current(checkouts.normal, remotes)


def test_failed_remote_keeps_the_checkout_and_fails_the_run(
    checkouts: Checkout, remotes: Remotes
) -> None:
    """An unreachable origin leaves its checkout intact and exits nonzero."""
    advance(remotes)
    assert run_root(checkouts).returncode == 0
    advance(remotes, message="newer", content="newer")
    broken = checkouts.root / "a-broken"
    clone(remotes.remote, broken)
    missing = f"file://{remotes.work}/missing.git"
    _ = git(broken, "remote", "set-url", "origin", missing)
    write(broken / "untracked", "keep")
    before = git(broken, "rev-parse", "HEAD")
    proc = run_root(checkouts)
    assert proc.returncode != 0, "a failed fetch fails the whole run"
    assert "summary: 3 updated, 1 failed" in proc.stdout + proc.stderr
    kept = (broken / "untracked").read_text(encoding="utf-8")
    assert kept.strip() == "keep"
    assert git(broken, "rev-parse", "HEAD") == before, "no ref was deleted"
    for repo in (checkouts.normal, checkouts.partial):
        assert_current(repo, remotes, content="newer")


def test_fetch_retries_once_and_then_succeeds(
    checkouts: Checkout, remotes: Remotes
) -> None:
    """A transiently failing upload-pack is retried after the delay."""
    advance(remotes)
    broken = checkouts.root / "a-broken"
    clone(remotes.remote, broken)
    transport = remotes.work / "upload-pack"
    _ = shell_script(transport, ONESHOT_TRANSPORT)
    _ = git(broken, "config", "remote.origin.uploadpack", str(transport))
    proc = run_root(checkouts)
    assert proc.returncode == 0, proc.stderr
    assert "summary: 4 updated, 0 failed" in proc.stdout + proc.stderr
    assert "retrying in 0 seconds" in proc.stderr
    assert Path(f"{transport}.attempted").is_file(), "the first attempt ran"
    assert_current(broken, remotes)


def test_stalled_fetch_times_out_and_preserves_the_checkout(
    checkouts: Checkout, remotes: Remotes, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A fetch exceeding the timeout counts as a failure and is retried once."""
    advance(remotes)
    broken = checkouts.root / "a-broken"
    clone(remotes.remote, broken)
    transport = remotes.work / "upload-pack"
    _ = shell_script(transport, "sleep 300")
    _ = git(broken, "config", "remote.origin.uploadpack", str(transport))
    write(broken / "untracked", "preserve")
    monkeypatch.setenv("VENDORED_FETCH_TIMEOUT", "0.2")
    monkeypatch.setenv("VENDORED_RETRY_DELAY", "0")
    assert not update_module().update_repo(broken)
    kept = (broken / "untracked").read_text(encoding="utf-8")
    assert kept.strip() == "preserve"
    assert git(broken, "rev-parse", "HEAD"), "the checkout still has HEAD"
    proc = run_root(checkouts, extra_env={"VENDORED_FETCH_TIMEOUT": "0.2"})
    assert proc.returncode != 0, "a stalled fetch fails the run"
    assert "summary: 3 updated, 1 failed" in proc.stdout + proc.stderr
    kept = (broken / "untracked").read_text(encoding="utf-8")
    assert kept.strip() == "preserve"


def test_symlinked_git_directory_is_refused(
    checkouts: Checkout, remotes: Remotes
) -> None:
    """A checkout whose .git is a symlink fails without harming the target."""
    advance(remotes)
    external = remotes.work / "external"
    clone(remotes.remote, external)
    link = checkouts.root / "external-link"
    link.mkdir()
    (link / ".git").symlink_to(external / ".git", target_is_directory=True)
    proc = run_root(checkouts)
    assert proc.returncode != 0, "a symlinked Git directory fails the run"
    assert "refusing external Git directory" in proc.stderr
    assert git(external, "symbolic-ref", "HEAD"), "the real clone is untouched"


def test_main_creates_a_missing_root(tmp_path: Path) -> None:
    """Running against an empty root creates it and reports zero checkouts."""
    root = tmp_path / "home" / "src" / "vendored"
    env = dict(os.environ)
    env["XDG_CACHE_HOME"] = str(tmp_path / "cache")
    proc = run_updater(str(root), env=env)
    assert proc.returncode == 0, proc.stderr
    assert root.is_dir()
    assert "summary: 0 updated, 0 failed" in proc.stdout


def test_main_requires_a_root_argument() -> None:
    """Without arguments the updater prints usage and exits nonzero."""
    proc = run_updater()
    assert proc.returncode != 0
    assert "usage: vendored-update ROOT" in proc.stderr


def update_module() -> Updater:
    """Return the loaded update module with its type narrowed.

    Returns:
        The updater module.
    """
    return cast("Updater", cast("object", update))


class Updater(Protocol):
    """The parts of update.py these tests call."""

    def update(self, repo: Path) -> None: ...

    def update_repo(self, repo: Path) -> bool: ...

    def main(self, argv: list[str]) -> int: ...

    def git_raw(
        self,
        repo: Path,
        *args: str,
        input_text: str | None = None,
        timeout: float | None = None,
        extra_env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]: ...

    def fetch(self, repo: Path) -> None: ...

    def disable_sparse(self, repo: Path) -> None: ...

    FetchError: type[Exception]


def test_main_defaults_the_cache_to_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without XDG_CACHE_HOME the lock lives below ~/.cache."""
    monkeypatch.delenv("XDG_CACHE_HOME", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    root = tmp_path / "root"
    assert update_module().main([str(root)]) == 0
    assert (tmp_path / ".cache" / "vendored-update.lock").exists()


def test_update_repo_reports_failures(
    checkouts: Checkout, remotes: Remotes, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failing repository prints the failed line and reports False."""
    broken = checkouts.root / "a-broken"
    clone(remotes.remote, broken)
    missing = f"file://{remotes.work}/missing.git"
    _ = git(broken, "remote", "set-url", "origin", missing)
    os.environ["VENDORED_RETRY_DELAY"] = "0"
    try:
        assert not update_module().update_repo(broken)
    finally:
        del os.environ["VENDORED_RETRY_DELAY"]
    err = capsys.readouterr().err
    assert f"vendored-update: failed {broken} (exit " in err


def test_update_repo_refuses_a_symlinked_git_directory(
    checkouts: Checkout, remotes: Remotes, capsys: pytest.CaptureFixture[str]
) -> None:
    """The refusal message names the checkout and fails without Git calls."""
    external = remotes.work / "external-refuse"
    clone(remotes.remote, external)
    link = checkouts.root / "link-refuse"
    link.mkdir()
    (link / ".git").symlink_to(external / ".git", target_is_directory=True)
    assert not update_module().update_repo(link)
    err = capsys.readouterr().err
    assert f"refusing external Git directory: {link}" in err


def test_invalid_sparse_config_fails_the_update(
    tmp_path: Path, remotes: Remotes, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A core.sparseCheckout value Git cannot parse stops the update."""
    monkeypatch.setenv("VENDORED_RETRY_DELAY", "0")
    repo = tmp_path / "repo"
    clone(remotes.remote, repo)
    _ = git(repo, "config", "core.sparseCheckout", "junk")
    with pytest.raises(update_module().FetchError):
        update_module().update(repo)


def test_corrupt_local_config_fails_the_sparse_read(
    tmp_path: Path, remotes: Remotes
) -> None:
    """A config file Git cannot parse fails the sparse checkout read."""
    repo = tmp_path / "repo"
    clone(remotes.remote, repo)
    with (repo / ".git" / "config").open("a", encoding="utf-8") as handle:
        _ = handle.write("[broken\n")
    with pytest.raises(update_module().FetchError):
        update_module().update(repo)


def make_raising_git_raw() -> object:
    """Wrap the real git_raw so get-regexp reads fail.

    Returns:
        The wrapped git_raw.
    """
    original = update_module().git_raw

    def raising_git_raw(
        repo: Path,
        *args: str,
        input_text: str | None = None,
        timeout: float | None = None,
        extra_env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        if "--get-regexp" in args:
            return subprocess.CompletedProcess([GIT, *args], 128, "", "")
        return original(
            repo, *args, input_text=input_text, timeout=timeout, extra_env=extra_env
        )

    return raising_git_raw


def test_regexp_read_propagates_exit_codes_other_than_one(
    tmp_path: Path, remotes: Remotes, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The partial-clone get-regexp read fails the update when Git errors."""
    repo = tmp_path / "repo"
    clone(remotes.remote, repo)
    monkeypatch.setattr(update, "git_raw", make_raising_git_raw())
    with pytest.raises(update_module().FetchError):
        update_module().update(repo)


def test_sparse_checkout_true_is_disabled(tmp_path: Path, remotes: Remotes) -> None:
    """A boolean true sparse setting triggers sparse-checkout disable."""
    repo = tmp_path / "repo"
    clone(
        remotes.remote,
        repo,
        "--depth=1",
        "--filter=blob:none",
        "--sparse",
        "--no-tags",
    )
    assert not (repo / "library" / "reference.txt").exists()
    os.environ["VENDORED_RETRY_DELAY"] = "0"
    try:
        update_module().update(repo)
    finally:
        del os.environ["VENDORED_RETRY_DELAY"]
    assert (repo / "library" / "reference.txt").exists()
    assert not list((repo / ".git").glob("*.lock"))
    assert not list((repo / ".git" / "objects" / "pack").glob("tmp_*"))


def test_main_reports_a_locked_run_in_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The in-process entry point also short-circuits on a held lock."""
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    cache = tmp_path / "cache"
    cache.mkdir()
    with lock_held(cache):
        assert update_module().main([str(tmp_path / "root")]) == 0


def test_fetch_retries_a_temporary_failure_in_process(
    tmp_path: Path, remotes: Remotes, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first fetch attempt failing once still updates the checkout."""
    repo = tmp_path / "repo"
    clone(remotes.remote, repo)
    advance(remotes)
    transport = remotes.work / "upload-pack-retry"
    _ = shell_script(transport, ONESHOT_TRANSPORT)
    _ = git(repo, "config", "remote.origin.uploadpack", str(transport))
    monkeypatch.setenv("VENDORED_RETRY_DELAY", "0")
    update_module().update(repo)
    assert Path(f"{transport}.attempted").is_file()
    assert_current(repo, remotes)


def test_update_succeeds_without_optional_config(
    tmp_path: Path, remotes: Remotes
) -> None:
    """A full clone without sparse or promisor keys updates in process."""
    repo = tmp_path / "repo"
    clone(remotes.remote, repo)
    advance(remotes)
    os.environ["VENDORED_RETRY_DELAY"] = "0"
    try:
        update_module().update(repo)
    finally:
        del os.environ["VENDORED_RETRY_DELAY"]
    assert_current(repo, remotes)


def test_fetch_succeeds_on_the_first_attempt_in_process(
    tmp_path: Path, remotes: Remotes, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The retry loop exits as soon as one fetch succeeds."""
    repo = tmp_path / "repo"
    clone(remotes.remote, repo)
    monkeypatch.setenv("VENDORED_RETRY_DELAY", "0")
    update_module().fetch(repo)
    assert git(repo, "rev-parse", "FETCH_HEAD") == remotes.commit


def test_sparse_config_with_other_errors_in_process(
    tmp_path: Path, remotes: Remotes, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The sparse read propagates exit codes other than one."""
    repo = tmp_path / "repo"
    clone(remotes.remote, repo)

    def failing_config(
        _repo: Path,
        *args: str,
        input_text: str | None = None,
        timeout: float | None = None,
        extra_env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        del input_text, timeout, extra_env
        return subprocess.CompletedProcess([GIT, *args], 2, "", "")

    monkeypatch.setattr(update, "git_raw", failing_config)
    with pytest.raises(update_module().FetchError):
        update_module().disable_sparse(repo)


def test_fetch_exhausts_both_attempts_in_process(
    tmp_path: Path, remotes: Remotes, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A fetch failing twice raises with the second exit status."""
    repo = tmp_path / "repo"
    clone(remotes.remote, repo)
    monkeypatch.setenv("VENDORED_RETRY_DELAY", "0")

    def always_failing(
        _repo: Path,
        *_args: str,
        **_kwargs: object,
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess([GIT], 1, "", "")

    monkeypatch.setattr(update, "git_raw", always_failing)
    with pytest.raises(update_module().FetchError):
        update_module().fetch(repo)
