"""End-to-end tests for update.py against a real release tree and fake service helpers.

Shares the GitHub fake of test_release.py: an HTTPS proxy on loopback tunneling
``github.com:443`` to a local TLS server. runuser, systemctl and ss are shell-script
stand-ins; the release binary is /proc/self/exe so a live process can masquerade as
the running service.
"""

import gzip
import hashlib
import io
import os
import shlex
import shutil
import ssl
import subprocess
import sys
import tarfile
import time
from collections.abc import Generator, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple, cast, final, override

if TYPE_CHECKING:
    import socket

import pytest

from conftest import loopback_server, requires_proc, shell_script

pytestmark = requires_proc

SCRIPT = Path(__file__).parents[1] / "update.py"
RELEASE_SCRIPT = Path(__file__).parents[1] / "release.py"
RELEASES = "/router-for-me/CLIProxyAPI/releases"
TAG_URL = "https://github.com/router-for-me/CLIProxyAPI/releases/tag"
ASSET_ARCH = {"amd64": "amd64", "arm64": "aarch64"}
ALL_PLATFORMS = (
    ("linux", "amd64"),
    ("linux", "arm64"),
    ("darwin", "amd64"),
    ("darwin", "arm64"),
)
FAKE_BINARY = (
    b'#!/bin/sh\nprintf "%s\\n" "$@" > "$CPA_ARGS_FILE"\nexit "${CPA_EXIT:-0}"\n'
)
CHECKSUM_NOISE = "\n".join([
    "",
    "not-a-checksum-line",
    "abc123  CLIProxyAPI_short_digest.tar.gz",
    f"{'z' * 64}  CLIProxyAPI_not_hex.tar.gz",
    f"{'0' * 64}  too many fields",
])

type Done = subprocess.CompletedProcess[str]
type Tls = tuple[Path, Path]


@dataclass(frozen=True)
class Reply:
    status: int = 200
    body: bytes = b""
    headers: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class GitHub:
    routes: dict[str, Reply]
    seen: list[str]
    env: dict[str, str]


def tarball(name: str, data: bytes = b"", kind: bytes = tarfile.REGTYPE) -> bytes:
    buffer = io.BytesIO()
    with (
        gzip.GzipFile(fileobj=buffer, mode="wb", mtime=0) as packed,
        tarfile.open(fileobj=packed, mode="w") as tar,
    ):
        info = tarfile.TarInfo(name)
        info.type = kind
        info.mode = 0o644
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


GOOD_ARCHIVE = tarball("cli-proxy-api", FAKE_BINARY)


def asset_name(version: str, os_name: str, arch: str) -> str:
    return f"CLIProxyAPI_{version}_{os_name}_{ASSET_ARCH[arch]}.tar.gz"


def publish(
    github: GitHub,
    version: str,
    *,
    archive: bytes = GOOD_ARCHIVE,
    digest: str | None = None,
) -> None:
    lines = [CHECKSUM_NOISE]
    for os_name, arch in ALL_PLATFORMS:
        asset = asset_name(version, os_name, arch)
        github.routes[f"{RELEASES}/download/v{version}/{asset}"] = Reply(body=archive)
        shown = digest or hashlib.sha256(archive).hexdigest().upper()
        lines.append(f"{shown}  {asset}")
    github.routes[f"{RELEASES}/download/v{version}/checksums.txt"] = Reply(
        body="\n".join(lines).encode()
    )
    github.routes[f"{RELEASES}/latest"] = Reply(
        302, headers=(("Location", f"{TAG_URL}/v{version}"),)
    )


@pytest.fixture(scope="session")
def tls_files(tmp_path_factory: pytest.TempPathFactory) -> Tls:
    directory = tmp_path_factory.mktemp("tls")
    cert, key = directory / "cert.pem", directory / "key.pem"
    openssl = shutil.which("openssl")
    assert openssl is not None
    _ = subprocess.run(  # noqa: S603 - fixed openssl argv, no shell
        [
            *(openssl, "req", "-x509", "-newkey", "ec", "-pkeyopt"),
            *("ec_paramgen_curve:prime256v1", "-nodes", "-days", "2"),
            *("-subj", "/CN=github.com", "-addext", "subjectAltName=DNS:github.com"),
            *("-addext", "basicConstraints=critical,CA:TRUE"),
            *("-keyout", str(key), "-out", str(cert)),
        ],
        check=True,
        capture_output=True,
    )
    return cert, key


@pytest.fixture
def github(tls_files: Tls) -> Iterator[GitHub]:
    cert, key = tls_files
    routes: dict[str, Reply] = {}
    seen: list[str] = []
    context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    context.load_cert_chain(cert, key)

    @final
    class Origin(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            seen.append(self.path)
            reply = routes.get(self.path, Reply(404))
            self.send_response(reply.status)
            for name, value in reply.headers:
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(reply.body)))
            self.end_headers()
            _ = self.wfile.write(reply.body)

        @override
        def log_message(self, format: str, *args: object) -> None:
            pass

    @final
    class Proxy(BaseHTTPRequestHandler):
        def do_CONNECT(self) -> None:
            self.send_response(200)
            self.end_headers()
            tunnel = context.wrap_socket(
                cast("socket.socket", self.connection), server_side=True
            )
            _ = Origin(tunnel, ("127.0.0.1", 0), self.server)
            tunnel.close()
            self.close_connection = True

        @override
        def log_message(self, format: str, *args: object) -> None:
            pass

    with loopback_server(Proxy) as server:
        proxy = f"http://127.0.0.1:{server.server_port}"
        env = {
            **{
                k: v
                for k, v in os.environ.items()
                if k.upper() not in {"HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY"}
            },
            "HTTPS_PROXY": proxy,
            "SSL_CERT_FILE": str(cert),
            "NIX_SSL_CERT_FILE": str(cert),
        }
        yield GitHub(routes, seen, env)


def install(github: GitHub, state: Path) -> Done:
    return subprocess.run(  # noqa: S603 - the installer under test, no shell
        [
            sys.executable,
            str(RELEASE_SCRIPT),
            "install",
            "--state",
            str(state),
            "--platform",
            "linux-amd64",
        ],
        check=False,
        capture_output=True,
        text=True,
        env={**github.env, "PYTHONPATH": str(Path(__file__).parents[5] / "lib")},
        timeout=60,
    )


def link_target(state: Path) -> str:
    return str((state / "current").readlink())


class Updater(NamedTuple):
    """update.py against a real release tree, with release 1.3.0 not yet installed."""

    state: Path
    old_binary: Path
    pid_file: Path
    restarts: Path
    env: dict[str, str]

    def run(self) -> Done:
        return subprocess.run(  # noqa: S603 - real updater with external service helpers
            [sys.executable, str(SCRIPT)],
            env=self.env,
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )

    @contextmanager
    def serving(self, binary: Path) -> Generator[int]:
        with subprocess.Popen(  # noqa: S603 - real executable in the release tree
            [str(binary), "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE
        ) as process:
            _ = self.pid_file.write_text(str(process.pid), encoding="utf-8")
            yield process.pid

    def restarted(self) -> list[str]:
        if not self.restarts.exists():
            return []
        return self.restarts.read_text(encoding="utf-8").splitlines()


def updater(github: GitHub, tmp_path: Path) -> Updater:
    state = tmp_path / "releases"
    archive = tarball("cli-proxy-api", Path("/proc/self/exe").read_bytes())
    publish(github, "1.2.3", archive=archive)
    done = install(github, state)
    assert done.returncode == 0, done.stderr
    old_binary = (state / "current/cli-proxy-api").resolve()
    publish(github, "1.3.0", archive=archive)

    helpers = tmp_path / "bin"
    helpers.mkdir()
    for name, content in {
        "release": (
            f"exec {shlex.quote(sys.executable)} "
            f'{shlex.quote(str(RELEASE_SCRIPT))} "$@"'
        ),
        "configure": (
            f"exec {shlex.quote(sys.executable)} "
            f'{shlex.quote(str(RELEASE_SCRIPT.with_name("configure.py")))} "$@"'
        ),
        "runuser": 'shift 3; exec "$@"',
        "ss": 'cat "$CPA_CONNECTIONS" 2>/dev/null || :',
        "systemctl": (
            'if [ "$1" = show ]; then cat "$CPA_PID_FILE" || exit 1; exit; fi\n'
            'printf "%s\\n" "$*" >> "$CPA_RESTARTS"\n'
            '[ ! -f "$CPA_RESTART_FAIL" ]'
        ),
    }.items():
        _ = shell_script(helpers / name, content)

    settings = tmp_path / "settings.yaml"
    secrets = tmp_path / "secrets.json"
    management_key = tmp_path / "management-key"
    _ = management_key.write_text("hub-key\n", encoding="utf-8")
    pid_file = tmp_path / "pid"
    restarts = tmp_path / "restarts"
    _ = settings.write_text("port: 8317\n", encoding="utf-8")
    _ = secrets.write_text('{"CLIPROXY_CREDENTIAL_POOLS": {}}', encoding="utf-8")
    env = {
        **github.env,
        "PATH": f"{helpers}:{os.environ['PATH']}",
        "PYTHONPATH": str(Path(__file__).parents[5] / "lib"),
        "CPA_PID_FILE": str(pid_file),
        "CPA_RESTARTS": str(restarts),
        "CPA_RESTART_FAIL": str(tmp_path / "restart-fail"),
        "CPA_ACCOUNT": "cliproxyapi",
        "CPA_RELEASES": str(state),
        "CPA_RELEASE": str(helpers / "release"),
        "CPA_CONFIGURE": str(helpers / "configure"),
        "CPA_SETTINGS": str(settings),
        "CPA_MODELS_CACHE": str(tmp_path / "models.json"),
        "CPA_RUNTIME_CONFIG": str(tmp_path / "runtime.yaml"),
        "CPA_SECRETS": str(secrets),
        "CPA_MANAGEMENT_KEY": str(management_key),
        "CPA_PORT": "8317",
        "CPA_CONNECTIONS": str(tmp_path / "connections"),
    }
    return Updater(state, old_binary, pid_file, restarts, env)


@pytest.mark.parametrize("failure", ["configure", "restart"])
def test_update_retries_selected_release_until_running(
    github: GitHub, tmp_path: Path, failure: str
) -> None:
    update = updater(github, tmp_path)
    secrets = Path(update.env["CPA_SECRETS"])
    restart_fail = Path(update.env["CPA_RESTART_FAIL"])
    valid_secrets = secrets.read_text(encoding="utf-8")
    if failure == "configure":
        _ = secrets.write_text("invalid", encoding="utf-8")
    else:
        restart_fail.touch()
    with update.serving(update.old_binary) as pid:
        done = update.run()
        assert done.returncode != 0
        assert link_target(update.state) == "versions/1.3.0/linux-amd64"
        assert Path(f"/proc/{pid}/exe").resolve() == update.old_binary
        _ = secrets.write_text(valid_secrets, encoding="utf-8")
        restart_fail.unlink(missing_ok=True)
        done = update.run()
        assert done.returncode == 0, done.stderr
        attempts = update.restarted()
        assert attempts == ["try-restart cliproxyapi.service"] * (
            1 if failure == "configure" else 2
        )
    # An unchanged running release must not restart.
    with update.serving(update.state / "current/cli-proxy-api"):
        done = update.run()
        assert done.returncode == 0, done.stderr
        assert update.restarted() == attempts
    # A stopped service stays stopped, with cache-only sync.
    _ = update.pid_file.write_text("0", encoding="utf-8")
    update.env["CPA_RUNTIME_CONFIG"] = str(tmp_path / "absent-runtime/config.yaml")
    done = update.run()
    assert done.returncode == 0, done.stderr
    assert update.restarted() == attempts
    assert not (tmp_path / "absent-runtime").exists()


def test_update_defers_restart_for_clients_for_at_most_a_day(
    github: GitHub, tmp_path: Path
) -> None:
    update = updater(github, tmp_path)
    _ = Path(update.env["CPA_CONNECTIONS"]).write_text(
        "0 0 127.0.0.1:8317 127.0.0.1:50000\n", encoding="utf-8"
    )
    with update.serving(update.old_binary):
        done = update.run()
        assert done.returncode == 0, done.stderr
        assert "deferring restart" in done.stdout
        assert update.restarted() == []
        day_ago = time.time() - 25 * 60 * 60
        os.utime(update.state / "current", (day_ago, day_ago), follow_symlinks=False)
        done = update.run()
        assert done.returncode == 0, done.stderr
        assert update.restarted() == ["try-restart cliproxyapi.service"]


def test_update_with_unreadable_exe_link_treats_release_as_not_running(
    github: GitHub, tmp_path: Path
) -> None:
    update = updater(github, tmp_path)
    # A pid that does not exist makes /proc/<pid>/exe unresolvable; the
    # selected release then differs from the empty running target.
    _ = update.pid_file.write_text("999999", encoding="utf-8")
    done = update.run()
    assert done.returncode == 0, done.stderr
    assert update.restarted() == ["try-restart cliproxyapi.service"]


def test_update_fails_when_systemctl_show_fails(github: GitHub, tmp_path: Path) -> None:
    update = updater(github, tmp_path)
    # No pid file at all: the fake systemctl-show fails, like a missing unit.
    done = update.run()
    assert done.returncode != 0
    assert update.restarted() == []


def test_update_fails_when_ss_fails(github: GitHub, tmp_path: Path) -> None:
    update = updater(github, tmp_path)
    _ = shell_script(Path(update.env["PATH"].split(":")[0]) / "ss", "exit 1")
    with update.serving(update.old_binary):
        done = update.run()
        assert done.returncode != 0
        assert update.restarted() == []
