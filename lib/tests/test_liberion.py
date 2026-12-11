"""Behavior of the shared script helpers, against temporary files."""

from __future__ import annotations

import json
import stat
from typing import TYPE_CHECKING

import liberion
import pytest
from liberion import Json, JsonObject

if TYPE_CHECKING:
    from pathlib import Path


def test_write_atomic_creates_parents_and_sets_mode(tmp_path: Path) -> None:
    target = tmp_path / "deep" / "state.json"
    liberion.write_json(target, {"a": [1, 2]}, mode=0o644)
    assert target.read_text(encoding="utf-8") == '{\n  "a": [\n    1,\n    2\n  ]\n}\n'
    assert stat.S_IMODE(target.stat().st_mode) == 0o644
    assert [path.name for path in target.parent.iterdir()] == ["state.json"]


def test_write_atomic_without_mode_keeps_private_temp_mode(tmp_path: Path) -> None:
    target = tmp_path / "x.txt"
    liberion.write_atomic(target, "hi")
    assert target.read_text(encoding="utf-8") == "hi"
    assert stat.S_IMODE(target.stat().st_mode) == 0o600


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        pytest.param('{"k": 1}', {"k": 1}, id="object"),
        pytest.param("[1]", None, id="not-object"),
        pytest.param("{", None, id="invalid"),
        pytest.param(None, None, id="missing"),
    ],
)
def test_read_json_object(
    tmp_path: Path, content: str | None, expected: JsonObject | None
) -> None:
    path = tmp_path / "f.json"
    if content is not None:
        _ = path.write_text(content, encoding="utf-8")
    assert liberion.read_json_object(path) == expected


def test_file_lock_excludes_a_second_holder(tmp_path: Path) -> None:
    lock = tmp_path / "locks" / "x.lock"
    with liberion.file_lock(lock) as held:
        assert held
        with liberion.file_lock(lock, wait=False) as second:
            assert second is False
    with liberion.file_lock(lock, wait=False) as again:
        assert again is True


def test_reconcile_owned_removes_stale_and_carries_failures(tmp_path: Path) -> None:
    state = tmp_path / "var" / "owned.json"
    liberion.write_json(
        state,
        [
            {"id": "keep", "v": "old"},
            {"id": "gone", "v": 1},
            {"id": "stuck", "v": 2},
            "noise",
        ],
    )
    removed: list[str] = []

    def remove(entry: JsonObject) -> bool:
        removed.append(str(entry["id"]))
        return entry["id"] == "gone"

    manifest: list[JsonObject] = [{"id": "keep", "v": "new"}, {"id": "added"}]
    liberion.reconcile_owned(state, manifest, key="id", remove=remove)
    assert sorted(removed) == ["gone", "stuck"]
    assert json.loads(state.read_text(encoding="utf-8")) == [
        {"id": "added"},
        {"id": "keep", "v": "new"},
        {"id": "stuck", "v": 2},
    ]
    assert stat.S_IMODE(state.stat().st_mode) == 0o644


def test_reconcile_owned_first_run_and_integer_keys(tmp_path: Path) -> None:
    state = tmp_path / "owned.json"
    liberion.reconcile_owned(
        state, [{"port": 443}, {"port": 80}], key="port", remove=lambda _: True
    )
    assert json.loads(state.read_text(encoding="utf-8")) == [
        {"port": 80},
        {"port": 443},
    ]


_MALFORMED: list[tuple[Json, list[JsonObject]]] = [
    ({"id": "x"}, []),
    ([], [{"id": True}]),
    ([], [{}]),
]


@pytest.mark.parametrize(
    ("recorded", "manifest"),
    _MALFORMED,
    ids=["state-not-list", "bool-key", "missing-key"],
)
def test_reconcile_owned_rejects_malformed(
    tmp_path: Path, recorded: Json, manifest: list[JsonObject]
) -> None:
    state = tmp_path / "owned.json"
    _ = state.write_text(json.dumps(recorded), encoding="utf-8")
    with pytest.raises(TypeError):
        liberion.reconcile_owned(state, manifest, key="id", remove=lambda _: True)
    assert json.loads(state.read_text(encoding="utf-8")) == recorded
