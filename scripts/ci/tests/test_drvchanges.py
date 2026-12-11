"""Exercise drvchanges.py through its CLI on a store of hand-written derivations."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).parents[1] / "drvchanges.py"


class Store:
    """A throwaway store directory standing in for /nix/store."""

    def __init__(self, root: Path) -> None:
        self.root: Path = root
        # Stands in for a rebuild: changes output hashes and nothing else.
        self.generation: str = ""
        root.mkdir()

    def path(self, name: str, version: str = "") -> Path:
        """Name a store path; ``version`` only changes its hash.

        Returns:
            The path, which need not exist yet.
        """
        hashed = hashlib.sha256(f"{name}:{version}".encode()).hexdigest()[:32]
        return self.root / f"{hashed}-{name}"

    def source(self, name: str, files: dict[str, str], version: str = "") -> Path:
        """Add a source tree holding ``files``.

        Returns:
            Its store path.
        """
        root = self.path(name, version)
        for relative, text in files.items():
            file = root / relative
            file.parent.mkdir(parents=True, exist_ok=True)
            _ = file.write_text(text, encoding="utf-8")
        return root

    def derivation(
        self,
        name: str,
        *,
        text: str = "",
        inputs: tuple[Path, ...] = (),
        sources: tuple[Path, ...] = (),
        expected: str = "",
    ) -> Path:
        """Write one ``.drv`` whose environment is ``text``.

        Returns:
            Its store path.
        """
        rebuild = f"{self.generation}{text}{inputs}{sources}{expected}"
        drv = self.path(f"{name}.drv", rebuild)
        outputs = [("out", str(self.path(name, self.generation)), "sha256", expected)]
        parts = (
            outputs,
            [(str(i), ["out"]) for i in inputs],
            [str(s) for s in sources],
            "x86_64-linux",
            "/bin/sh",
            ["-e"],
            [("text", text)],
        )
        _ = drv.write_text(f"Derive{parts!r}", encoding="utf-8")
        return drv


def run(
    tmp_path: Path,
    store: Store,
    before: dict[str, Path],
    after: dict[str, Path],
) -> str:
    """Compare two sets of targets, keyed by flake attribute.

    Returns:
        The script's output.
    """
    files: list[str] = []
    for label, targets in (("before", before), ("after", after)):
        listed = [
            {"attr": attr, "name": attr.split(".")[-1], "drvPath": str(drv)}
            for attr, drv in targets.items()
        ]
        file = tmp_path / f"{label}.json"
        _ = file.write_text(json.dumps(listed), encoding="utf-8")
        files.append(str(file))
    done = subprocess.run(  # noqa: S603 - fixed script and temporary store
        [sys.executable, str(SCRIPT), *files],
        env={**os.environ, "NIX_STORE_DIR": str(store.root)},
        check=True,
        capture_output=True,
        text=True,
    )
    return done.stdout


def test_inputs_that_only_moved_are_not_reported(tmp_path: Path) -> None:
    store = Store(tmp_path / "store")

    def build(version: str) -> Path:
        store.generation = version
        shared = store.derivation("shared")
        left = store.derivation("left", text=f"{shared}", inputs=(shared,))
        right = store.derivation("right", text=f"{shared}", inputs=(shared,))
        whole = store.source("source", {"unrelated": version}, version)
        fetched = store.derivation("fetched", text=f"mirror {version}", expected="abc")
        return store.derivation(
            "system",
            text=f"{left} {right} {fetched} {whole}",
            inputs=(left, right, fetched),
            sources=(whole,),
        )

    assert not run(tmp_path, store, {"a.system": build("1")}, {"a.system": build("2")})


def test_only_the_derivation_with_new_text_is_named(tmp_path: Path) -> None:
    store = Store(tmp_path / "store")

    def build(script: str) -> Path:
        updater = store.derivation("updater", text=script)
        return store.derivation("system", text=f"{updater}", inputs=(updater,))

    output = run(tmp_path, store, {"x.solna": build("old")}, {"x.solna": build("new")})

    assert output == "\n### solna: changed derivations\n\n- `~ updater`\n"


def test_source_files_count_by_content_not_by_location(tmp_path: Path) -> None:
    store = Store(tmp_path / "store")

    def build(version: str, relative: str, body: str) -> Path:
        tree = store.source("source", {relative: body}, version)
        return store.derivation("tool", text=f"cp {tree}/{relative}", sources=(tree,))

    old = build("1", "lib/merge.py", "same")
    moved = build("2", "scripts/merge.py", "same")
    edited = build("3", "lib/merge.py", "different")

    assert not run(tmp_path, store, {"a.x": old}, {"a.x": moved})
    assert "`~ tool`" in run(tmp_path, store, {"a.x": old}, {"a.x": edited})


def test_directory_inputs_are_compared_by_everything_inside(tmp_path: Path) -> None:
    store = Store(tmp_path / "store")

    def build(version: str, link: str, gone: str) -> Path:
        tree = store.source("config", {"nested/file": "body"}, version)
        (tree / "link").symlink_to(link)
        missing = store.path(gone, version)
        return store.derivation("wm", text=f"{tree} {missing}", sources=(tree, missing))

    old = build("1", "nested/file", "absent")

    assert not run(
        tmp_path, store, {"a.x": old}, {"a.x": build("2", "nested/file", "absent")}
    )
    assert "`~ wm`" in run(
        tmp_path, store, {"a.x": old}, {"a.x": build("3", "nested", "absent")}
    )


def test_long_lists_are_cut_and_unmatched_targets_ignored(tmp_path: Path) -> None:
    store = Store(tmp_path / "store")

    def build(body: str) -> Path:
        parts = tuple(
            store.derivation(f"part-{i:02}", text=f"{body} {i}") for i in range(42)
        )
        return store.derivation("system", inputs=parts)

    old, new = build("old"), build("new")
    output = run(
        tmp_path,
        store,
        {"a.x": old, "devShells.s.default": old, "a.removed": old},
        {"a.x": new, "devShells.s.default": new, "a.added": new},
    )

    assert output.count("###") == 1
    assert "- `~ part-39`\n- ... and 2 more\n" in output
