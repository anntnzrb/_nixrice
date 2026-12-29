"""Install, update, configure, link, and prune the T3 Code user service."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, cast

import liberion
import merge_settings

if TYPE_CHECKING:
    from http.client import HTTPResponse

type JsonObject = dict[str, liberion.Json]

CLAUDE_INSTANCE = "claudeAgent"
QUOTA_SOURCE = "cliproxy"
LINK_MARGIN = timedelta(days=14)
MCP_PROTOCOL = "2025-06-18"
SERVER_WAITS = (5, 10, 15, 30, 60)
BUSY_RUN_STATES = ("queued", "preparing", "starting", "running", "waiting")


@dataclass(frozen=True, slots=True)
class Context:
    """Host paths and declared configuration."""

    home: Path
    channel: str
    settings: Path
    gateway: str
    management_key: Path | None
    npx: str

    @property
    def runtime(self) -> Path:
        """Directory holding the installed runtimes.

        Returns:
            The runtime directory under the T3 home.
        """
        return self.home / "runtime"

    @property
    def userdata(self) -> Path:
        """Directory holding settings and state.

        Returns:
            The userdata directory under the T3 home.
        """
        return self.home / "userdata"

    @property
    def database(self) -> Path:
        """Database holding threads and runs.

        Returns:
            The database path under the userdata directory.
        """
        return self.userdata / "statev2.sqlite"


@dataclass(frozen=True, slots=True)
class PeerLink:
    """A one-way link from this T3 server to another one."""

    environment: str
    label: str
    expires: datetime


class Args(argparse.Namespace):
    """Parsed command line."""

    command: str = ""
    channel: str = ""
    settings: Path = Path()
    gateway: str = ""
    management_key: Path | None = None
    npx: str = ""


def say(message: str) -> None:
    """Print a message prefixed with the tool name."""
    _ = sys.stdout.write(f"t3: {message}\n")
    _ = sys.stdout.flush()


def installed_binary(ctx: Context) -> Path | None:
    """Find the executable of the runtime the service currently runs.

    Returns:
        The executable path, or None when no runtime is active.
    """
    state = liberion.read_json_object(ctx.runtime / "service-state.json") or {}
    version = state.get("activeVersion")
    if not isinstance(version, str) or not version:
        return None
    binary = ctx.runtime / "versions" / version / "t3"
    return binary if os.access(binary, os.X_OK) else None


def busy_threads(database: Path, instance: str | None = None) -> int:
    """Count threads with an unsettled run, background task or native subagent.

    The last two outlive the run that started them. T3 settles all three when it
    restarts, except in deleted threads, which therefore do not count.

    Args:
        database: T3's state database.
        instance: Provider instance to count, or None for all of them.

    Returns:
        The number of busy threads.
    """
    marks = ", ".join("?" for _ in BUSY_RUN_STATES)
    query = f"""
        SELECT count(DISTINCT thread_id) FROM (
            SELECT thread_id, provider_instance_id
            FROM orchestration_v2_projection_runs
            WHERE status IN ({marks})
            UNION ALL
            SELECT thread_id, provider_instance_id
            FROM orchestration_v2_projection_provider_threads
            WHERE CASE WHEN json_valid(payload_json)
                THEN json_array_length(payload_json, '$.pendingBackgroundTasks') > 0
                ELSE 0 END
            UNION ALL
            SELECT thread_id, provider_instance_id
            FROM orchestration_v2_projection_subagents
            WHERE origin = 'provider_native'
                AND status IN ('pending', 'running', 'waiting')
        )
        WHERE (? IS NULL OR provider_instance_id = ?) AND thread_id NOT IN (
            SELECT thread_id FROM orchestration_v2_projection_threads
            WHERE deleted_at IS NOT NULL
        )
    """  # noqa: S608 - only "?" placeholders are interpolated
    with closing(
        sqlite3.connect(f"file:{database}?mode=ro", uri=True, timeout=10)
    ) as conn:
        row = cast(
            "tuple[int] | None",
            conn.execute(query, (*BUSY_RUN_STATES, instance, instance)).fetchone(),
        )
    return row[0] if row else 0


def gateway_models(gateway: str) -> list[liberion.Json] | None:
    """List non-Anthropic gateway models as Claude custom models.

    Returns:
        The models, or None when the gateway is unreachable or malformed.
    """
    request = urllib.request.Request(  # noqa: S310 - fixed tailnet gateway
        f"{gateway.rstrip('/')}/models",
        headers={"x-api-key": "keyless", "anthropic-version": "2023-06-01"},
    )
    try:
        with cast(
            "HTTPResponse",
            urllib.request.urlopen(request, timeout=10),  # noqa: S310 - fixed tailnet gateway
        ) as response:
            payload = liberion.parse_json(response.read())
    except (OSError, ValueError):
        return None
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, list):
        return None
    models: list[liberion.Json] = []
    for model in data:
        if not isinstance(model, dict) or model.get("owned_by") == "anthropic":
            continue
        slug, name = model.get("id"), model.get("display_name")
        if isinstance(slug, str) and slug:
            entry: JsonObject = {"slug": slug}
            if isinstance(name, str) and name:
                entry["name"] = name
            models.append(entry)
    return models


def claude_is_idle(database: Path) -> bool:
    """Check that no Claude thread works, reporting why when one may.

    Returns:
        Whether Claude is idle.
    """
    try:
        busy = busy_threads(database, CLAUDE_INSTANCE)
    except sqlite3.Error as error:
        say(f"cannot tell whether Claude works ({error}); its models are unchanged")
        return False
    if busy:
        say(f"Claude works in {busy} thread(s); postponing its models")
    return not busy


def refresh_claude_models(ctx: Context, path: Path, *, first: bool) -> None:
    """Replace Claude's custom models in the settings file while Claude is idle.

    A changed list makes T3 close idle Claude sessions, which can drop the result of
    a background task that just ended. A first install has no sessions, and may not
    have a database to ask yet.
    """
    live = liberion.read_json_object(path) or {}
    instances = live.get("providerInstances")
    instance = instances.get(CLAUDE_INSTANCE) if isinstance(instances, dict) else None
    if not isinstance(instance, dict) or not instance.get("enabled"):
        return
    models = gateway_models(ctx.gateway)
    if models is None:
        say("gateway catalog unreachable; Claude models unchanged")
        return
    config = instance.get("config")
    if not isinstance(config, dict):
        config = {}
        instance["config"] = config
    if config.get("customModels") == models:
        return
    if not first and not claude_is_idle(ctx.database):
        return
    config["customModels"] = models
    say(f"Claude custom models -> {len(models)} gateway models")
    liberion.write_json(path, live)


def declare_quota_source(path: Path, gateway: str, key_file: Path) -> None:
    """Add the gateway as a usage-limit source unless it is already declared.

    T3 moves the key to its secret store and redacts it in the settings file, so
    writing the source again on every run would make T3 rewrite the file each time.
    """
    live = liberion.read_json_object(path) or {}
    sources = live.get("usageLimitSources")
    if not isinstance(sources, dict):
        sources = {}
        live["usageLimitSources"] = sources
    url = gateway.rstrip("/").removesuffix("/v1")
    source = sources.get(QUOTA_SOURCE)
    if isinstance(source, dict) and source.get("url") == url:
        return
    try:
        key = key_file.read_text(encoding="utf-8").strip()
    except OSError as error:
        say(f"cannot read the management key ({error}); usage limits unchanged")
        return
    sources[QUOTA_SOURCE] = {"kind": "cliproxy", "url": url, "managementKey": key}
    say(f"usage limits -> {url}")
    liberion.write_json(path, live)


def apply_settings(ctx: Context, *, first: bool = False) -> None:
    """Merge declared settings into the server and desktop client files.

    Keys the declaration does not set, including ones changed from a client,
    survive. The server reloads its file while running; desktop clients read
    theirs when they open.
    """
    server = ctx.userdata / "settings.json"
    _ = merge_settings.apply(ctx.settings, server)
    if ctx.management_key is not None:
        declare_quota_source(server, ctx.gateway, ctx.management_key)
    refresh_claude_models(ctx, server, first=first)
    _ = merge_settings.apply(
        ctx.settings.with_name("client-settings.json"),
        ctx.userdata / "client-settings.json",
        into_key="settings",
    )


def run(argv: list[str]) -> int:
    """Echo and run a command.

    Returns:
        The command's result.
    """
    say("+ " + " ".join(argv))
    return subprocess.call(argv)  # noqa: S603 - argv built from fixed paths


def bootstrap(ctx: Context) -> int:
    """Install the service from the registry on a host without T3.

    Returns:
        The exit status.
    """
    if run([ctx.npx, "-y", f"t3@{ctx.channel}", "service", "install"]) != 0:
        return 1
    apply_settings(ctx, first=True)
    binary = installed_binary(ctx)
    return run([str(binary), "service", "restart"]) if binary else 1


def stable_version(channel: str) -> str | None:
    """Use the authenticated gh wrapper without passing its token to T3.

    Returns:
        An exact stable version, or None to use T3's channel lookup.
    """
    gh = os.environ.get("T3_GH")
    if channel != "stable" or not gh:
        return None
    try:
        response = subprocess.run(  # noqa: S603 - Nix supplies the gh executable
            [
                gh,
                "api",
                "--hostname",
                "github.com",
                "repos/pingdotgg/t3code/releases/latest",
                "--jq",
                ".tag_name",
            ],
            capture_output=True,
            check=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        say("gh lookup failed; using T3's channel lookup")
        return None
    tag = response.stdout.strip()
    return tag[1:].decode() if re.fullmatch(rb"v[0-9]+\.[0-9]+\.[0-9]+", tag) else None


def update(ctx: Context) -> int:
    """Install the channel head, restarting the service only when idle.

    Returns:
        The exit status.
    """
    binary = installed_binary(ctx)
    if binary is None:
        say("not installed; bootstrapping")
        return bootstrap(ctx)
    apply_settings(ctx)
    try:
        busy = busy_threads(ctx.database)
    except sqlite3.Error as error:
        say(f"cannot tell whether threads run ({error}); not updating")
        return 1
    if busy:
        say(f"{busy} thread(s) running; postponing the update")
        return 0
    version = stable_version(ctx.channel)
    target = [version] if version else ["--channel", ctx.channel]
    return run([str(binary), "update", "--yes", *target])


def sync(ctx: Context) -> int:
    """Apply server and desktop settings and refresh Claude models.

    Returns:
        The exit status.
    """
    if installed_binary(ctx) is None:
        say("not installed yet; nothing to sync")
        return 0
    apply_settings(ctx)
    return 0


def peer_links(database: Path) -> list[PeerLink]:
    """List the links this server holds to other machines.

    Returns:
        The links, ordered by label.
    """
    with closing(
        sqlite3.connect(f"file:{database}?mode=ro", uri=True, timeout=10)
    ) as conn:
        rows = cast(
            "list[tuple[str, str, str]]",
            conn.execute(
                """SELECT environment_id, label, expires_at
                FROM peer_environment_links ORDER BY label"""
            ).fetchall(),
        )
    return [
        PeerLink(environment, label, datetime.fromisoformat(expires))
        for environment, label, expires in rows
    ]


def live_origin(ctx: Context) -> str | None:
    """Wait up to two minutes for the local server, which may be starting.

    Returns:
        The address of the server, or None when nothing answers there.
    """
    for wait in (*SERVER_WAITS, 0):
        runtime = liberion.read_json_object(ctx.userdata / "server-runtime.json") or {}
        origin = str(runtime.get("origin"))
        try:
            with cast(
                "HTTPResponse",
                urllib.request.urlopen(origin, timeout=10),  # noqa: S310 - the local server's own address
            ):
                return origin
        except urllib.error.HTTPError:
            return origin
        except (OSError, ValueError):
            time.sleep(wait)
    return None


def mcp_post(
    origin: str, headers: dict[str, str], body: JsonObject
) -> tuple[str | None, JsonObject]:
    """Send one message to the local server's MCP endpoint.

    Returns:
        The MCP session the server names, and its reply, empty for a notification.
    """
    request = urllib.request.Request(  # noqa: S310 - the local server's own address
        f"{origin}/mcp",
        json.dumps(body).encode(),
        {
            "content-type": "application/json",
            "accept": "application/json, text/event-stream",
            **headers,
        },
    )
    with cast(
        "HTTPResponse",
        urllib.request.urlopen(request, timeout=60),  # noqa: S310 - the local server's own address
    ) as response:
        text = response.read().decode()
        session = response.headers.get("mcp-session-id")
    events = [
        line.removeprefix("data:")
        for line in text.splitlines()
        if line.startswith("data:")
    ]
    # In an event stream the reply is the last event, after any progress.
    message = events[-1] if events else text
    reply = liberion.parse_json(message) if message.strip() else {}
    return session, reply if isinstance(reply, dict) else {}


def open_mcp(origin: str, token: str) -> dict[str, str]:
    """Open an MCP session on the local server.

    Returns:
        The headers every later call of the session needs.
    """
    headers = {"authorization": f"Bearer {token}"}
    session, _ = mcp_post(
        origin,
        headers,
        {
            "jsonrpc": "2.0",
            "id": 0,
            "method": "initialize",
            "params": {
                "protocolVersion": MCP_PROTOCOL,
                "capabilities": {},
                "clientInfo": {"name": "t3-links", "version": "1"},
            },
        },
    )
    headers |= {
        "mcp-session-id": session or "",
        "mcp-protocol-version": MCP_PROTOCOL,
    }
    _ = mcp_post(
        origin, headers, {"jsonrpc": "2.0", "method": "notifications/initialized"}
    )
    return headers


def call_link(origin: str, headers: dict[str, str], link: PeerLink) -> bool:
    """Read a linked machine once, which makes it renew the link.

    Returns:
        Whether the local server accepted the call. A machine that does not answer
        is reported, but it is not a rejected call.
    """
    call: JsonObject = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {
            "name": "t3_environment_read",
            "arguments": {"environmentId": link.environment},
        },
    }
    try:
        _, reply = mcp_post(origin, headers, call)
    except (OSError, ValueError) as error:
        say(f"T3 rejected the call to {link.label} ({error})")
        return False
    result = reply.get("result")
    if not isinstance(result, dict):
        say(f"T3 rejected the call to {link.label}")
        return False
    if result.get("isError"):
        say(f"{link.label} did not answer: {json.dumps(result.get('content'))}")
    else:
        say(f"{link.label} answered")
    return True


def call_links(origin: str, token: str, links: list[PeerLink]) -> bool:
    """Call every linked machine, whatever happens to the others.

    Returns:
        Whether the local server accepted the login and every call.
    """
    try:
        headers = open_mcp(origin, token)
    except (OSError, ValueError) as error:
        say(f"the T3 server refused the link calls ({error})")
        return False
    rejected = [link for link in links if not call_link(origin, headers, link)]
    return not rejected


def refresh_links(ctx: Context) -> int:
    """Keep the links to other machines alive by using each one.

    T3 ends a link that is unused for 30 days, and only a new pairing code brings
    it back.

    Returns:
        The exit status: 1 when T3 rejects the calls or a link is about to expire.
    """
    binary = installed_binary(ctx)
    if binary is None:
        say("not installed yet; no links to refresh")
        return 0
    try:
        links = peer_links(ctx.database)
    except sqlite3.Error as error:
        say(f"cannot read the links ({error})")
        return 1
    if not links:
        return 0
    origin = live_origin(ctx)
    if origin is None:
        say("the T3 server does not answer; no link was used")
        return 1
    issue = [
        *(str(binary), "auth", "session", "issue", "--json", "--ttl", "5m"),
        *("--subject", "mcp-client", "--scope", "orchestration:read"),
        *("--label", "t3-links"),
    ]
    try:
        issued = subprocess.run(  # noqa: S603 - argv built from fixed paths
            issue, capture_output=True, check=True, timeout=60
        )
        session = liberion.parse_json(issued.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        session = None
    match session:
        case {"token": str(token), "sessionId": str(identifier)}:
            pass
        case _:
            say("T3 did not issue a session for the link calls")
            return 1
    try:
        accepted = call_links(origin, token, links)
    finally:
        revoked = run([str(binary), "auth", "session", "revoke", identifier]) == 0
    limit = datetime.now(UTC) + LINK_MARGIN
    expiring = [link for link in peer_links(ctx.database) if link.expires < limit]
    for link in expiring:
        say(f"the link to {link.label} ends {link.expires:%Y-%m-%d}; replace it")
    return 0 if accepted and revoked and not expiring else 1


def runtime_marker(path: Path) -> str:
    """Read runtime metadata or a launcher shim when present.

    Returns:
        The text, or an empty string for a missing or non-text file.
    """
    try:
        return path.read_text(encoding="utf-8")
    except (FileNotFoundError, UnicodeDecodeError):
        return ""


def runtime_references() -> str:
    """Collect service unit and CLI launcher runtime references.

    Returns:
        Unit and launcher paths/text that may still name an installed runtime.
    """
    home = Path.home()
    units = (
        home / "Library/LaunchAgents/com.t3tools.t3code.service.plist",
        home / ".config/systemd/user/t3code.service",
    )
    launchers = {
        home / ".local/bin/t3",
        Path(os.environ.get("T3CODE_INSTALL_BIN_DIR", home / ".local/bin")) / "t3",
    }
    if launcher := shutil.which("t3"):
        launchers.add(Path(launcher))
    references = [runtime_marker(unit) for unit in units]
    references.extend(
        f"{launcher.resolve()}\n{runtime_marker(launcher)}"
        for launcher in sorted(launchers)
    )
    return "\n".join(references)


def runtime_complete(path: Path) -> bool:
    """Check for a regular, readable completion marker matching the runtime.

    Returns:
        Whether the runtime has a valid completion marker.
    """
    marker = path / ".install-complete"
    try:
        return marker.is_file() and runtime_marker(marker).strip() == path.name
    except OSError:
        return False


def prune(ctx: Context) -> int:
    """Remove superseded runtimes when idle, keeping one for rollback.

    Returns:
        The exit status.
    """
    state = liberion.read_json_object(ctx.runtime / "service-state.json") or {}
    version = state.get("activeVersion")
    if not isinstance(version, str) or not version:
        say("no active runtime; nothing to prune")
        return 0
    pending = state.get("update")
    if isinstance(pending, dict) and pending.get("status") == "pending":
        say("an update is pending; postponing runtime pruning")
        return 0
    try:
        busy = busy_threads(ctx.database)
    except sqlite3.Error as error:
        say(f"cannot tell whether threads run ({error}); not pruning")
        return 1
    if busy:
        say(f"{busy} thread(s) running; postponing runtime pruning")
    versions = ctx.runtime / "versions"
    if busy or not versions.is_dir():
        return 0
    try:
        references = runtime_references()
    except OSError as error:
        say(f"cannot read runtime references ({error}); not pruning")
        return 1
    others = sorted(
        (
            path
            for path in versions.iterdir()
            if not path.name.startswith(".")
            and not path.is_symlink()
            and path.is_dir()
            and runtime_complete(path)
            and path.name != version
            and f"versions/{path.name}/" not in references
        ),
        key=lambda path: (path.stat().st_mtime, path.name),
        reverse=True,
    )
    for path in others[1:]:
        shutil.rmtree(path)
        say(f"removed runtime {path.name}")
    return 0


def main(argv: list[str] | None = None) -> int:
    """Run the command line.

    Returns:
        The exit status.
    """
    parser = argparse.ArgumentParser(prog="t3ctl")
    _ = parser.add_argument("command", choices=("update", "sync", "links", "prune"))
    _ = parser.add_argument("--channel", required=True, choices=("stable", "nightly"))
    _ = parser.add_argument("--settings", required=True, type=Path)
    _ = parser.add_argument("--gateway", required=True)
    _ = parser.add_argument("--management-key", type=Path)
    _ = parser.add_argument("--npx", required=True)
    args = parser.parse_args(argv, namespace=Args())
    ctx = Context(
        home=Path(os.environ.get("T3CODE_HOME") or Path.home() / ".t3"),
        channel=args.channel,
        settings=args.settings,
        gateway=args.gateway,
        management_key=args.management_key,
        npx=args.npx,
    )
    commands = {"update": update, "sync": sync, "links": refresh_links, "prune": prune}
    return commands[args.command](ctx)


if __name__ == "__main__":
    raise SystemExit(main())
