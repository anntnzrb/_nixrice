"""Shared test scaffolding: loopback servers, static GET handlers, fakes, narrowing.

The helpers here exist in two shapes: importable functions every suite shares
(``load_module``, the JSON narrowers) and pytest fixtures/harness builders for
loopback HTTP fakes and shell-script stand-ins.
"""

from __future__ import annotations

import importlib.util
import json
import socket
import sys
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, TypeIs, cast, override

import pytest
import yaml

if TYPE_CHECKING:
    from collections.abc import Generator
    from types import ModuleType

requires_proc = pytest.mark.skipif(
    not Path("/proc/self/exe").exists(),
    reason="needs Linux /proc; checks.python runs it on Linux",
)

type Json = str | int | float | bool | list[Json] | dict[str, Json] | None


@contextmanager
def loopback_server(
    handler_cls: type[BaseHTTPRequestHandler],
) -> Generator[ThreadingHTTPServer]:
    """Serve handler_cls on loopback in a daemon thread; shut down on exit.

    Args:
        handler_cls: The request handler class to serve.

    Yields:
        The bound server; its port is ``server.server_port``.
    """
    with ThreadingHTTPServer(("127.0.0.1", 0), handler_cls) as server:
        thread = threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
        )
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()


def load_module(name: str, path: Path) -> ModuleType:
    """Load a Python file as a module, registered in sys.modules.

    Args:
        name: Module name for the import machinery.
        path: File to execute.

    Returns:
        The executed module.
    """
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def is_dict(value: object) -> TypeIs[dict[str, object]]:
    """Narrow an untyped value to a string-keyed dictionary.

    Args:
        value: The value to test.

    Returns:
        Whether it is a dict.
    """
    return isinstance(value, dict)


def json_dict(text: str) -> dict[str, object]:
    """Parse JSON text as an object; json.loads is typed Any, so narrow it.

    Args:
        text: JSON text.

    Returns:
        The parsed object.
    """
    loaded = cast("object", json.loads(text))
    assert is_dict(loaded)
    return loaded


def yaml_dict(text: str) -> dict[str, object]:
    """Parse YAML text as a mapping; yaml.safe_load is typed Any, so narrow it.

    Args:
        text: YAML text.

    Returns:
        The parsed mapping.
    """
    loaded = cast("object", yaml.safe_load(text))
    assert is_dict(loaded)
    return loaded


def entries(data: dict[str, object], key: str) -> list[dict[str, object]]:
    """Narrow ``data[key]`` to a list of dictionaries.

    Args:
        data: The parsed document.
        key: The key holding a list of mappings.

    Returns:
        The list of mappings.
    """
    value = data[key]
    assert isinstance(value, list)
    result: list[dict[str, object]] = []
    for item in value:
        assert is_dict(item)
        result.append(item)
    return result


def json_obj(data: Json) -> dict[str, Json]:
    """Narrow parsed JSON to an object; fails the test otherwise.

    Args:
        data: Parsed JSON.

    Returns:
        The same value as a dictionary.
    """
    assert isinstance(data, dict)
    return data


def json_at(data: Json, *path: str) -> Json:
    """Follow object keys through parsed JSON; fails the test on a missing step.

    Args:
        data: Parsed JSON.
        path: Keys to follow in order.

    Returns:
        The value at the path.
    """
    for key in path:
        assert isinstance(data, dict), f"{key!r} is not inside an object"
        data = data[key]
    return data


def free_port() -> int:
    """Bind and release a loopback port, returning its number.

    Returns:
        A port that was free moments ago; inherently racy, fine for tests.
    """
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        # getsockname is typed Any; an AF_INET socket yields (host, port)
        return cast("tuple[str, int]", probe.getsockname())[1]


def shell_script(path: Path, body: str, *, mode: int = 0o755) -> Path:
    """Write an executable ``#!/bin/sh`` script.

    Args:
        path: Where the script lives.
        body: Shell commands; the shebang and trailing newline are added.
        mode: Permission bits, executable by default.

    Returns:
        The same path, for chaining.
    """
    _ = path.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
    path.chmod(mode)
    return path


def static_get_server(
    routes: dict[str, tuple[int, bytes]],
    *,
    default: tuple[int, bytes] = (404, b""),
    content_type: str | None = None,
    seen_headers: list[dict[str, str]] | None = None,
) -> type[BaseHTTPRequestHandler]:
    """Build a handler class answering every GET from a static path map.

    Args:
        routes: Request path to ``(status, body)``.
        default: Reply for paths missing from ``routes``; with empty ``routes``
            every path gets it.
        content_type: Optional Content-Type header on every reply.
        seen_headers: When given, each request's headers are appended here.

    Returns:
        A handler class for ``loopback_server``.
    """

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if seen_headers is not None:
                seen_headers.append(dict(self.headers.items()))
            status, body = routes.get(self.path, default)
            self.send_response(status)
            if content_type is not None:
                self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            _ = self.wfile.write(body)

        @override
        def log_message(self, format: str, *args: object) -> None:
            pass

    return Handler
