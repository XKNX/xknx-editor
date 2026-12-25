"""Shared context and helpers for the embedded MCP server's tool modules.

The MCP server runs on its own thread (uvicorn), but the GUI's ``project``/``catalog`` services wrap
non-thread-safe SQLAlchemy sessions and per-frame caches. Every tool that touches them therefore
runs its body on the imgui main thread via :attr:`McpContext.run_on_ui` (a
:class:`~editor_gui.concurrency.MainThreadExecutor`), which serialises MCP access with the GUI's own
per-frame reads and writes. Bus operations instead go through the connection service, which already
schedules onto the KNX event loop thread-safely and returns a ``concurrent.futures.Future``.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import inspect
from collections.abc import Callable, Generator
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, Protocol, TypeVar, cast

import anyio
from fastmcp import Context
from fastmcp.exceptions import ToolError
from mcp.types import ToolAnnotations

from editor_gui.concurrency import raise_on_refusal
from editor_gui.plugins.catalog.online_catalog import OnlineCatalogError
from xknxeditor.prod.errors import ArchiveError
from xknxeditor.proj import ProjectStorageError
from xknxeditor.proj.core.whole_file import write_whole

if TYPE_CHECKING:
    from fastmcp import FastMCP

    from editor_gui.plugins.backups.service import BackupService
    from editor_gui.plugins.base import Logger, PluginAPI
    from editor_gui.plugins.connection.controller import (
        ConnectionController,
    )
    from editor_gui.plugins.connection.plugin import ConnectionPlugin
    from editor_gui.plugins.connection.service import ConnectionService
    from editor_gui.plugins.connection.session import ConnectionSession
    from editor_gui.plugins.home_assistant.service import HomeAssistantService
    from editor_gui.plugins.keyring.service import KeyringService
    from editor_gui.plugins.monitor.service import MonitorService
    from editor_gui.plugins.project.plugin import ProjectPlugin
    from editor_gui.plugins.project.program_queue import QueueItem
    from editor_gui.plugins.recover.service import RecoverService
    from editor_gui.settings_model import SettingsModel

T = TypeVar("T")

# What a tool does to its environment (the project, files, the catalog, the editor's settings and
# connection, the devices on the bus), told to the client as MCP tool annotations:
# - "read": changes nothing.
# - "write": changes only what is easily set back: project edits project_undo reverts that add or
#   change elements, additions to the catalog, the editor's settings, recording, the connection.
# - "destructive": removes or replaces data (removing, unlinking, deleting, clearing, compacting,
#   copying onto other devices, replacing the open project), writes files outside the project, or
#   acts on devices on the bus (programming, addresses, restarts, resets, group writes, DALI).
ToolKind = Literal["read", "write", "destructive"]

# Substrings that mark an argument as secret; its value is never logged. A substring denylist (not an
# exact name) so future args like ``auth_token`` or ``api_key`` are redacted without revisiting this.
_SECRET_ARG_MARKERS = (
    "password",
    "token",
    "secret",
    "credential",
    "passphrase",
    "authentication",
)

# Arguments that are secret only in a specific tool: the same name is harmless elsewhere, so a
# substring marker would over-redact (e.g. ``code`` is a device FDSK here but a language code in
# catalog_set_online_language). Keyed by tool name -> set of secret argument names.
_SECRET_ARGS_BY_TOOL: dict[str, frozenset[str]] = {
    "project_add_device_certificate": frozenset({"code"}),
    "catalog_alternative_verify_registration": frozenset({"verification_code"}),
}

# Settings whose value settings_set never logs.
_SECRET_SETTINGS = frozenset({"mcp_token"})

# Large upload arguments: logged as a length summary, never their full content.
_BULK_ARGS = frozenset({"data_base64"})


def _is_secret_arg(name: str) -> bool:
    lowered = name.lower()
    return any(marker in lowered for marker in _SECRET_ARG_MARKERS)


def _redact_args(tool: str, kwargs: dict[str, Any]) -> dict[str, Any]:
    """Tool-call arguments with secrets masked and bulk uploads summarized by length."""
    secret_here = _SECRET_ARGS_BY_TOOL.get(tool, frozenset())
    if tool == "settings_set" and kwargs.get("key") in _SECRET_SETTINGS:
        secret_here = secret_here | {"value"}
    redacted: dict[str, Any] = {}
    for name, value in kwargs.items():
        if isinstance(value, Context):
            continue  # the server context injected by fastmcp, not a client argument
        if _is_secret_arg(name) or name in secret_here:
            redacted[name] = "***"
        elif name in _BULK_ARGS and isinstance(value, str):
            redacted[name] = f"<{len(value)} chars>"
        else:
            redacted[name] = _without_nested_secrets(value)
    return redacted


def _without_nested_secrets(value: Any) -> Any:
    """``value`` with the secrets in it masked: the operations of ``project_batch`` and other
    arguments are lists and dicts with arguments of their own."""
    if isinstance(value, dict):
        return {
            key: "***" if _is_secret_arg(str(key)) else _without_nested_secrets(item)
            for key, item in cast("dict[Any, Any]", value).items()
        }
    if isinstance(value, list):
        return [_without_nested_secrets(item) for item in cast("list[Any]", value)]
    return value


# Exceptions the services raise for ordinary bad input / expected failures: surfaced to the MCP
# client as a clean ToolError rather than an opaque internal error. Deliberately does NOT include
# broad types like RuntimeError, so genuine defects surface as internal errors instead of being
# reported to the client as ordinary bad input.
_EXPECTED_ERRORS = (
    KeyError,
    ValueError,
    FileNotFoundError,
    TimeoutError,
    OnlineCatalogError,
    ArchiveError,
    ProjectStorageError,
)


def _all_tools() -> str:
    """Tool discovery without search: every tool is listed."""
    return "all"


class ProjectBusyError(ToolError):
    """Project I/O prevented a request from starting."""


class StaleProjectError(ToolError):
    """The project changed after the client read it."""


@dataclass
class McpContext:
    """The live GUI services the MCP tools drive, plus the main-thread marshaller."""

    api: PluginAPI
    run_on_ui: Callable[
        ..., Any
    ]  # run_on_ui(fn: Callable[[], T], *, timeout: float = ...) -> T
    connection_plugin: ConnectionPlugin | None
    monitor: MonitorService
    keyring: KeyringService
    log: Logger
    # The project plugin, for button presses;
    # None where no GUI runs them (tests).
    project_plugin: ProjectPlugin | None = None
    # The backups of the open project; None where no GUI runs them (tests).
    backups: BackupService | None = None
    # The program's settings, when supplied by the host.
    settings: SettingsModel | None = None
    # The recovery of devices from the bus (the Recover window); None where no GUI runs it.
    recover: RecoverService | None = None
    # The open project in Home Assistant's KNX integration; None where no GUI runs it.
    home_assistant: HomeAssistantService | None = None
    # How clients discover tools: "all", "search" or "catalog" (the setting Tool Discovery).
    tool_discovery: Callable[[], str] = _all_tools

    # In-memory connection state for tests without a connection plugin.
    connection_session: ConnectionSession | None = None

    @property
    def connection(self) -> ConnectionController:
        """The live controller, or an in-memory session when running without a panel."""
        if self.connection_plugin is not None:
            return self.connection_plugin.controller
        if self.connection_session is None:
            from editor_gui.plugins.connection.session import ConnectionSession

            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                loop = None
            self.connection_session = ConnectionSession(self.api, loop=loop)
        return self.connection_session.controller

    def require_live_connection(self) -> ConnectionController:
        """Only the editor owns and shuts down the KNX-Async loop."""
        return self.require_connection_plugin().controller

    def require_connection_plugin(self) -> ConnectionPlugin:
        """Return the plugin for operations that need a live editor connection."""
        if self.connection_plugin is None:
            raise ToolError("Opening or changing a live connection requires the editor")
        return self.connection_plugin

    def run_project_edit(
        self,
        edit: Callable[[], dict[str, Any]],
        expected_project_revision: str | None,
        *,
        timeout: float = 30.0,
    ) -> dict[str, Any]:
        """Check the client's revision, edit and read the resulting revision under one lock."""
        project = self.api.project

        def _edit() -> dict[str, Any]:
            if (
                expected_project_revision is not None
                and expected_project_revision != project.project_revision
            ):
                raise StaleProjectError(
                    "The project changed since you read it. Read it again, then retry."
                )
            result = edit()
            return {**result, "project_revision": project.project_revision}

        return self.run_locked(_edit, timeout=timeout)

    def run_locked(self, fn: Callable[[], T], *, timeout: float = 30.0) -> T:
        """Run ``fn`` on the UI thread while holding the shared project/catalog lock non-blocking.

        The GUI runs a ``.knxproj`` import / project open on a background worker that holds this
        re-entrant ``io_lock`` for the whole write. A concurrent MCP call touching the same
        (non-thread-safe) SQLAlchemy session would race it, so we acquire the lock without blocking
        and, if a background writer holds it, reject with a clear ``project busy`` error rather than
        return partial data or corrupt state. Use this for every project/catalog access; use plain
        ``run_on_ui`` only for state that does not touch those services."""
        lock = self.api.catalog.io_lock

        def _guarded() -> T:
            if not lock.acquire(blocking=False):
                raise ProjectBusyError(
                    "project busy: an import, an open or a longer edit is in progress; retry "
                    "shortly"
                )
            token = raise_on_refusal.set(True)
            try:
                return fn()
            finally:
                raise_on_refusal.reset(token)
                lock.release()

        return self.run_on_ui(_guarded, timeout=timeout)


def change_project(
    ctx: McpContext, change: Callable[[], None], *, timeout: float
) -> list[str]:
    """Run ``change``, which opens or closes a project, and return the messages about local copies
    of projects on a network drive it caused (the GUI shows them too)."""
    project = ctx.api.project

    def run() -> list[str]:
        before = len(project.notices)
        change()
        return [text for _level, text in project.notices[before:]]

    return ctx.run_locked(run, timeout=timeout)


# The operation the tool call of this thread started in the editor's operations queue.
_started_operation: ContextVar[int | None] = ContextVar(
    "started_operation", default=None
)

_OPERATION_ID_DOC = (
    "\n\nThe result also has ``operation_id``, the operation's entry in connection_operations "
    "(left out when nothing was queued)."
)


def note_operation(item: QueueItem) -> None:
    """Remember the operation the running tool call started: a tool registered with
    ``queued=True`` returns its id. Call it on the tool's own thread, not on the UI thread."""
    _started_operation.set(item.operation_id)


def _with_operation_id(result: Any) -> Any:
    operation_id = _started_operation.get()
    if operation_id is None or not isinstance(result, dict):
        return result
    return {**cast("dict[str, Any]", result), "operation_id": operation_id}


class ToolDecorator(Protocol):
    """``@tool(kind, open_world=..., queued=...)``: see :func:`make_tool`."""

    def __call__(
        self, kind: ToolKind, *, open_world: bool = False, queued: bool = False
    ) -> Callable[[Callable[..., T]], Callable[..., T]]: ...


def tool_annotations(kind: ToolKind, *, open_world: bool = False) -> ToolAnnotations:
    """The MCP annotations of a tool of ``kind`` (see :data:`ToolKind`); ``open_world`` for a tool
    that reaches the bus, the network or the internet."""
    return ToolAnnotations(
        read_only_hint=kind == "read",
        destructive_hint=kind == "destructive",
        open_world_hint=open_world,
    )


def make_tool(mcp: FastMCP, ctx: McpContext) -> ToolDecorator:
    """Return ``tool``: ``@tool(kind)`` registers a function as an MCP tool with uniform error
    translation, its annotations telling the client what it does (see :data:`ToolKind`).
    ``queued`` for a tool that starts an operation in the editor's operations queue: its result (a
    dict) gets the ``operation_id``, and its description says so.

    Expected service errors become :class:`ToolError` (a clean client-facing message); anything else
    propagates as an internal error.
    """

    def tool(
        kind: ToolKind, *, open_world: bool = False, queued: bool = False
    ) -> Callable[[Callable[..., T]], Callable[..., T]]:
        # A bare ``@tool`` would pass the function as the kind and register nothing.
        if kind not in ("read", "write", "destructive"):
            raise TypeError(
                f'tool kind must be "read", "write" or "destructive", not {kind!r}'
            )
        annotations = tool_annotations(kind, open_world=open_world)

        def decorator(fn: Callable[..., T]) -> Callable[..., T]:
            @functools.wraps(fn)
            def wrapper(*args: Any, **kwargs: Any) -> T:
                # Log every tool call so the GUI log shows what the LLM is doing (secrets redacted).
                logged = _redact_args(fn.__name__, kwargs)
                ctx.log.info("tool call", tool=fn.__name__, args=logged)
                token = _started_operation.set(None)
                try:
                    result = fn(*args, **kwargs)
                    return _with_operation_id(result) if queued else result
                except ToolError as exc:
                    ctx.log.warning("tool error", tool=fn.__name__, error=str(exc))
                    raise
                except _EXPECTED_ERRORS as exc:
                    ctx.log.warning(
                        "tool error",
                        tool=fn.__name__,
                        error=f"{type(exc).__name__}: {exc}",
                    )
                    raise ToolError(f"{type(exc).__name__}: {exc}") from exc
                finally:
                    _started_operation.reset(token)

            if queued:
                wrapper.__doc__ = inspect.cleandoc(fn.__doc__ or "") + _OPERATION_ID_DOC
            mcp.tool(wrapper, annotations=annotations)
            return wrapper

        return decorator

    return tool


@contextlib.contextmanager
def writing(path: str | Path) -> Generator[None]:
    """Around writing the file ``path`` a client chose: a ToolError says why it could not be."""
    try:
        yield
    except OSError as exc:
        raise ToolError(f"cannot write {str(path)!r}: {exc}") from exc


def write_file(path: str | Path, data: bytes) -> None:
    """Write ``data`` to the file ``path`` a client chose, as a whole; when it fails (ToolError), an
    existing one is unchanged."""
    with writing(path):
        write_whole(path, data)


def require_project(ctx: McpContext) -> None:
    """Raise a ToolError when no project is open (most project tools need one)."""
    if not ctx.api.project.is_open:
        raise ToolError("no project is open; call project_open or project_new first")


def no_connection(
    connection: ConnectionService, otherwise: str, prefix: str = ""
) -> ToolError:
    """Why nothing reaches the bus: the bus monitor that holds the interface (after ``prefix``),
    or ``otherwise`` while there is just no connection."""
    if connection.busmonitor_active:
        return ToolError(
            f"{prefix}the bus monitor is running, nothing can be sent or downloaded until it is "
            "stopped (in the Bus Monitor, which connects again, or with connection_disconnect)"
        )
    return ToolError(otherwise)


def send_progress(
    mcp_ctx: Context | None,
    progress: float,
    total: float | None = None,
    message: str | None = None,
    *,
    timeout: float = 2.0,
) -> None:
    """Send an MCP progress notification to the client from a synchronous tool body.

    A tool that declares a ``Context | None`` parameter gets the server context injected; pass it
    here while a long bus or import operation runs so a capable client can show a progress bar.
    ``report_progress`` is a coroutine bound to the server's event loop, and sync tool bodies run in
    the worker threadpool, so the update is marshalled back onto the loop through anyio's blocking
    portal. Delivery is bounded by ``timeout`` so a stalled or slow client cannot hold up the calling
    thread (which is driving a long operation's wait loop and must stay responsive to its deadline).
    A no-op when no context was injected (headless server, direct test call), when the client did not
    ask for progress, or when there is no portal (not run in the threadpool)."""
    if mcp_ctx is None:
        return

    async def _send() -> None:
        with anyio.move_on_after(timeout):
            await mcp_ctx.report_progress(progress, total, message)

    with contextlib.suppress(RuntimeError):
        anyio.from_thread.run(_send)
