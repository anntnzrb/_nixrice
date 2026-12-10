"""Shared test scaffolding: loopback servers, path-loaded modules, JSON narrowing."""

from __future__ import annotations

import importlib.util
import json
import sys
import threading
from contextlib import contextmanager
from http.server import ThreadingHTTPServer
from typing import TYPE_CHECKING, TypeIs, cast

import yaml

if TYPE_CHECKING:
    from collections.abc import Generator
    from http.server import BaseHTTPRequestHandler
    from pathlib import Path
    from types import ModuleType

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
