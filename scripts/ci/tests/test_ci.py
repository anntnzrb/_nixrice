"""Exercise the pure helpers of ci.py through in-process module loading."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest

from conftest import is_dict, load_module, yaml_dict

if TYPE_CHECKING:
    from collections.abc import Callable

SCRIPT = Path(__file__).parents[1] / "ci.py"


def run(*args: str, stdin: str = "") -> subprocess.CompletedProcess[str]:
    """Run ci.py with fixed arguments.

    Returns:
        The completed process.
    """
    return subprocess.run(  # noqa: S603 - fixed interpreter and script
        [sys.executable, str(SCRIPT), *args],
        check=False,
        capture_output=True,
        text=True,
        input=stdin,
    )


def load(name: str, attr: str) -> object:
    """Load one attribute of ci.py as an object for casting.

    Returns:
        The attribute, un narrowed.
    """
    module = load_module(name, SCRIPT)
    return cast("object", getattr(module, attr))


def test_usage_error_without_or_with_unknown_subcommand() -> None:
    for args in ((), ("nope",)):
        done = run(*args)
        assert done.returncode == 2
        assert "usage:" in done.stderr


type Json = str | int | float | bool | list[Json] | dict[str, Json] | None


def test_flatten_scalars_lists_and_none() -> None:
    flatten = cast("Callable[[Json], list[str]]", load("ci_pure", "flatten"))
    rows = flatten({
        "mach": {
            "packages": ["/nix/store/HASH-foo", "bar"],
            "nested": {"on": True, "off": False, "nothing": None},
            "multiline": "a\nb",
        }
    })
    assert "mach multiline = a\\nb" in rows
    assert "mach nested.nothing = null" in rows
    assert "mach nested.on = true" in rows
    assert "mach nested.off = false" in rows
    assert "mach packages.[] = /nix/store/HASH-foo" in rows
    assert len(rows) == len(set(rows))


def report_diff() -> Callable[[list[str], list[str]], str]:
    """Load report_diff freshly for one test.

    Returns:
        The function.
    """
    return cast(
        "Callable[[list[str], list[str]], str]",
        load(f"ci_report_{id(object())}", "report_diff"),
    )


def test_report_diff_sections_cap_and_signs() -> None:
    render = report_diff()
    before = [f"mach key{i} = old" for i in range(41)]
    after = [f"mach key{i} = new" for i in range(41)] + ["zed added = yes"]
    out = render(before, after)
    assert "\n### mach\n" in out
    assert "\n### zed\n" in out
    assert "- ... and 42 more" in out
    assert "- `- key0 = old`" in out
    assert "- `+ key0 = new`" in out
    assert out.count("- `") == 41


def test_report_diff_empty_when_identical() -> None:
    assert not report_diff()(["a b = c"], ["a b = c"])


def test_report_diff_hidden_rows_closed_before_new_machine() -> None:
    before = [f"aaa k{i} = x" for i in range(45)]
    assert "- ... and 5 more" in report_diff()(before, [])


def test_probe_args_hosts_and_shards() -> None:
    probe_args = cast("Callable[[str], str]", load("ci_probe_args", "probe_args"))
    assert not probe_args("")
    assert probe_args("nixos-probe") == 'target = "nixos-probe";'
    assert probe_args("home-probe/1/2") == (
        'target = "home-probe"; part = 1; parts = 2;'
    )
    for bad in (
        "bogus",
        "bogus/0/1",
        "home-probe/",
        "home-probe/0",
        "home-probe/x/2",
        "home-probe/2/2",
        "home-probe/0/2/0",
    ):
        with pytest.raises(SystemExit) as err:
            _ = probe_args(bad)
        assert err.value.code == 2


def test_ci_workflow_runs_every_probe_shard() -> None:
    root = SCRIPT.parents[2]
    text = (root / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    value: object = yaml_dict(text)
    for key in ("jobs", "probe-shards", "strategy", "matrix", "target"):
        assert is_dict(value)
        value = value[key]
    targets = cast("list[str]", value)
    counts = {
        host: sum(target.startswith(f"{host}/") for target in targets)
        for host in cast("tuple[str, ...]", load("ci_probe_hosts", "PROBE_HOSTS"))
    }
    assert all(counts.values())
    assert targets == [
        f"{host}/{part}/{parts}"
        for host, parts in counts.items()
        for part in range(parts)
    ]


def test_snapshot_rows_orders_kinds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = load_module("ci_snap", SCRIPT)
    targets = [
        {
            "attr": 'homeConfigurations."u@w".activationPackage',
            "name": "u@w",
            "system": "x86_64-linux",
            "drvPath": "/nix/store/h.drv",
        },
        {
            "attr": "nixosConfigurations.a.config.system.build.toplevel",
            "name": "a",
            "system": "x86_64-linux",
            "drvPath": "/nix/store/n.drv",
        },
        {
            "attr": "darwinConfigurations.m.system",
            "name": "m",
            "system": "aarch64-darwin",
            "drvPath": "/nix/store/d.drv",
        },
    ]

    def fake_targets(_flake: str, *, all_targets: bool = False) -> list[dict[str, str]]:
        del all_targets
        return targets

    monkeypatch.setattr(module, "eval_targets", fake_targets)
    snapshot = cast(
        "Callable[[Path, list[str]], str]", cast("object", module.snapshot_rows)
    )
    out = snapshot(tmp_path, ["home", "nixos"])
    assert out == "home.u@w /nix/store/h.drv\nnixos.a /nix/store/n.drv\n"
    assert not snapshot(tmp_path, [])
