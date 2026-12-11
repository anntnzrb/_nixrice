"""Behavior of route-guard.py driven through load_module with fake executables."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Protocol, cast

from conftest import load_module, shell_script

if TYPE_CHECKING:
    import pytest

SCRIPT = Path(__file__).parents[1] / "route-guard.py"
module = load_module("tailscale_route_guard", SCRIPT)


class Guard(Protocol):
    """The parts of route-guard.py these tests call."""

    def main(self, argv: list[str] | None = None) -> int: ...


guard = cast("Guard", cast("object", module))


def install_fakes(
    tmp_path: Path,
    *,
    interfaces: dict[str, str],
    netstat: str = "",
) -> tuple[dict[str, str], Path]:
    """Write ifconfig/netstat/route stand-ins.

    Returns:
        The module constants to patch and the route calls file.
    """
    ifaces_list = tmp_path / "ifaces"
    _ = ifaces_list.write_text(" ".join(interfaces), encoding="utf-8")
    ifconf = tmp_path / "ifconfig"
    bodies: list[str] = []
    for name, addrs in interfaces.items():
        out = tmp_path / f"ifconf-{name}"
        _ = out.write_text(addrs, encoding="utf-8")
        bodies.append(f'if [ "$1" = "{name}" ]; then cat {out}; exit; fi')
    _ = shell_script(
        ifconf,
        'if [ "$1" = -l ]; then cat '
        + str(ifaces_list)
        + "; exit; fi\n"
        + "\n".join(bodies)
        + "\nexit 1",
    )
    routes = tmp_path / "route-calls"
    netstat_file = tmp_path / "netstat-out"
    _ = netstat_file.write_text(netstat, encoding="utf-8")
    netstat_bin = tmp_path / "netstat"
    _ = shell_script(netstat_bin, f"cat {netstat_file}")
    route_bin = tmp_path / "route"
    _ = shell_script(route_bin, f"printf '%s\\n' \"$*\" >> {routes}")
    return (
        {
            "IFCONFIG": str(ifconf),
            "NETSTAT": str(netstat_bin),
            "ROUTE": str(route_bin),
        },
        routes,
    )


def patch(monkeypatch: pytest.MonkeyPatch, constants: dict[str, str]) -> None:
    for name, value in constants.items():
        monkeypatch.setattr(module, name, value)


TS_ADDRS = (
    "\tinet 100.64.0.1 netmask 0xff000000\n\tinet6 fd7a:115c:a1e0::1 prefixlen 64\n"
)
OTHER_CGNAT = "\tinet 100.99.0.1 netmask 0xffffffff\n"
PLAIN = "\tinet 192.168.1.1 netmask 0xffffff00\n"


def test_adds_route_when_missing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    constants, routes = install_fakes(
        tmp_path,
        interfaces={"utun9": TS_ADDRS, "en0": PLAIN},
        netstat="Destination        Gateway\n",
    )
    patch(monkeypatch, constants)
    assert guard.main() == 0
    assert routes.read_text(encoding="utf-8").strip() == (
        "-q -n add -inet 100.64.0.0/10 -iface utun9"
    )


def test_skips_when_route_exists(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    constants, routes = install_fakes(
        tmp_path,
        interfaces={"utun9": TS_ADDRS},
        netstat="Destination        Gateway\n100.64/10          link#22\n",
    )
    patch(monkeypatch, constants)
    assert guard.main() == 0
    assert not routes.exists()


def test_exits_without_tailscale_iface(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    constants, routes = install_fakes(
        tmp_path,
        interfaces={"en0": PLAIN, "utun1": OTHER_CGNAT},
    )
    patch(monkeypatch, constants)
    assert guard.main() == 0
    assert not routes.exists()


def test_exits_when_other_iface_holds_cgnat(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    constants, routes = install_fakes(
        tmp_path,
        interfaces={"utun9": TS_ADDRS, "utun1": OTHER_CGNAT},
    )
    patch(monkeypatch, constants)
    assert guard.main() == 0
    assert not routes.exists()


def test_ignores_interfaces_without_cgnat(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    constants, routes = install_fakes(
        tmp_path,
        interfaces={"en0": PLAIN},
    )
    patch(monkeypatch, constants)
    assert guard.main() == 0
    assert not routes.exists()


def test_route_failure_propagates(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    constants, routes = install_fakes(
        tmp_path,
        interfaces={"utun9": TS_ADDRS},
    )
    patch(monkeypatch, constants)
    _ = shell_script(
        Path(constants["ROUTE"]),
        f"printf '%s\\n' \"$*\" >> {routes}\nexit 1",
    )
    assert guard.main() == 1
