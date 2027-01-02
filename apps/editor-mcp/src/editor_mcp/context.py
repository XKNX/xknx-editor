"""Shared context and helpers for the embedded MCP server's tool modules.

The MCP server runs on its own thread (uvicorn), but the GUI's ``project``/``catalog`` services wrap
non-thread-safe SQLAlchemy sessions and per-frame caches. Every tool that touches them therefore
runs its body on the imgui main thread via :attr:`McpContext.run_on_ui` (a
:class:`~xknxeditor.app.concurrency.MainThreadExecutor`), which serialises MCP access with the GUI's own
per-frame reads and writes. Bus operations instead go through the connection service, which already
schedules onto the KNX event loop thread-safely and returns a ``concurrent.futures.Future``.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import inspect
import threading
from collections.abc import Callable, Generator
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any, Literal, Protocol, TypeVar, cast

import anyio
from fastmcp import Context
from fastmcp.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import AfterValidator, Field

from xknxeditor.app.concurrency import refusals_raised
from xknxeditor.app.file_names import full_path
from xknxeditor.app.plugins.catalog.online_catalog import OnlineCatalogError
from xknxeditor.namespaces.xml_text import invalid_xml_character
from xknxeditor.prod.errors import ArchiveError
from xknxeditor.proj import ProjectStorageError
from xknxeditor.proj.core.event_store import history_from
from xknxeditor.proj.core.whole_file import write_whole

if TYPE_CHECKING:
    from fastmcp import FastMCP

    from xknxeditor.app.browser_files import BrowserFiles
    from xknxeditor.app.integrations import Integration
    from xknxeditor.app.plugins.backups.service import BackupService
    from xknxeditor.app.plugins.base import Logger, PluginAPI
    from xknxeditor.app.plugins.connection.controller import (
        ConnectionController,
    )
    from xknxeditor.app.plugins.connection.service import ConnectionService
    from xknxeditor.app.plugins.keyring.service import KeyringService
    from xknxeditor.app.plugins.monitor.service import MonitorService
    from xknxeditor.app.plugins.project.program_queue import QueueItem
    from xknxeditor.app.plugins.recover.service import RecoverService
    from xknxeditor.app.settings_model import SettingsModel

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

# The parameter of a tool that names a file or folder on the editor's computer. The tool gets its full
# path, also for "~/…" in the home folder, and returns that one.
HostPath = Annotated[str, AfterValidator(full_path)]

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
    "config_app_use": frozenset({"actions", "read"}),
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


# Tools whose texts go to the bus as they are and are stored nowhere.
_ANY_CHARACTER_TOOLS = frozenset({"monitor_send_write"})


def _check_characters(value: Any, name: str) -> None:
    """Raise a ToolError when a text in the argument ``name`` has a character no project file can
    hold: an export would have to change it, or could not be read again."""
    if isinstance(value, str):
        if (character := invalid_xml_character(value)) is not None:
            raise ToolError(
                f"{name} contains the character U+{ord(character):04X}, which a project file "
                "cannot hold; leave it out (a line break is U+000A)"
            )
    elif isinstance(value, dict):
        for key, item in cast("dict[Any, Any]", value).items():
            _check_characters(item, f"{name}.{key}")
    elif isinstance(value, list | tuple):
        for index, item in enumerate(cast("list[Any]", value)):
            _check_characters(item, f"{name}[{index}]")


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


type RegisterTools = Callable[[FastMCP, McpContext], None]


def _all_tools() -> str:
    """Tool discovery without search: every tool is listed."""
    return "all"


def _may_not_only_read() -> bool:
    return False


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
    live_connection: ConnectionController | None
    monitor: MonitorService
    keyring: KeyringService
    log: Logger
    # The backups of the open project; None where no GUI runs them (tests).
    backups: BackupService | None = None
    # The program's settings, when supplied by the host.
    settings: SettingsModel | None = None
    # The recovery of devices from the bus (the Recover window); None where no GUI runs it.
    recover: RecoverService | None = None
    integrations: tuple[Integration, ...] = ()
    # Registrations from running integrations followed by the interface's own tools.
    integration_tools: tuple[RegisterTools, ...] = ()
    # How clients discover tools: "all", "search" or "catalog" (the setting Tool Discovery).
    tool_discovery: Callable[[], str] = _all_tools
    # Whether clients may only read (the setting Read Only).
    read_only: Callable[[], bool] = _may_not_only_read
    # The browser starts after the editor has constructed its plugins.
    browser_files: Callable[[], BrowserFiles | None] = lambda: None
    # Held by the product import that runs (see editor_mcp.product_import).
    product_import_lock: threading.Lock = field(default_factory=threading.Lock)

    @property
    def connection(self) -> ConnectionController:
        """The live controller, or an in-memory session when running without a panel."""
        if self.live_connection is None:
            return self._offline_connection
        return self.live_connection

    @functools.cached_property
    def _offline_connection(self) -> ConnectionController:
        from xknxeditor.app.plugins.connection.session import ConnectionSession

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        return ConnectionSession(self.api, loop=loop).controller

    def require_live_connection(self) -> ConnectionController:
        """Only the editor owns and shuts down the KNX-Async loop."""
        if self.live_connection is None:
            raise ToolError("Opening or changing a live connection requires the editor")
        return self.live_connection

    def with_live_connection(
        self, fn: Callable[[ConnectionController], T]
    ) -> Callable[[], T]:
        """Require the editor's controller when the UI callback runs."""
        return lambda: fn(self.require_live_connection())

    def run_project_edit(
        self,
        edit: Callable[[], dict[str, Any]],
        *,
        timeout: float = 30.0,
    ) -> dict[str, Any]:
        """Edit and read the resulting revision under one lock."""
        project = self.api.project

        def _edit() -> dict[str, Any]:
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
        guard = _revision_guard.get()

        def _guarded() -> tuple[T, str | None]:
            if not lock.acquire(blocking=False):
                raise ProjectBusyError(
                    "project busy: an import, an open or a longer edit is in progress; retry "
                    "shortly"
                )
            try:
                with refusals_raised():
                    if guard is not None:
                        guard.check(self.api.project.project_revision)
                    with history_from("mcp"):
                        result = fn()
                    return (
                        result,
                        self.api.project.project_revision
                        if guard is not None
                        else None,
                    )
            finally:
                lock.release()

        # Keep the revision from inside the lock. Other clients can edit before we resume.
        result, revision = self.run_on_ui(_guarded, timeout=timeout)
        if guard is not None and revision is not None:
            guard.expected = revision
        return result

    def on_script_finished(self) -> Callable[[Any], None] | None:
        """A button script may make its changes on later UI frames, after the press."""
        guard = _revision_guard.get()
        if guard is None:
            return None

        def finished(_future: Any) -> None:
            guard.completed = self.api.project.project_revision

        return finished

    def guard_completion[**P, R](self, fn: Callable[P, R]) -> Callable[P, R]:
        """Check again when the queue applies the result on a later UI frame."""
        guard = _revision_guard.get()
        if guard is None:
            return fn

        def apply(*args: P.args, **kwargs: P.kwargs) -> R:
            guard.check(self.api.project.project_revision)
            result = fn(*args, **kwargs)
            guard.completed = self.api.project.project_revision
            return result

        return apply


# How long a switch of the project waits for the edit in a field, which takes a few frames.
_OPEN_EDIT_SECONDS = 5.0


def replace_project[R](
    ctx: McpContext, change: Callable[[], R], *, timeout: float
) -> R:
    """Run ``change``, which opens or closes a project, and return its result. What the user is
    typing into a field is stored in the project before; when ``change`` fails and the project is
    still the same, the typing goes on in the field."""
    project = ctx.api.project
    after_open_edit = ctx.api.after_open_edit
    if after_open_edit is None:
        return ctx.run_locked(change, timeout=timeout)
    stored = threading.Event()
    session = 0

    def left() -> None:
        nonlocal session
        session = project.download_generation
        stored.set()

    ctx.run_on_ui(lambda: after_open_edit(left), timeout=timeout)
    stored.wait(_OPEN_EDIT_SECONDS)

    def resume() -> None:
        if project.download_generation == session:
            if ctx.api.resume_open_edit:
                ctx.api.resume_open_edit()
        elif ctx.api.drop_open_edit:
            ctx.api.drop_open_edit()

    def change_and_drop() -> R:
        result = change()
        if ctx.api.drop_open_edit:
            ctx.api.drop_open_edit()
        return result

    try:
        return ctx.run_locked(change_and_drop, timeout=timeout)
    except Exception:
        # The failure is what the client is told, also when the UI does not answer any more.
        with contextlib.suppress(Exception):
            ctx.run_on_ui(resume, timeout=_OPEN_EDIT_SECONDS)
        raise


def change_project(
    ctx: McpContext, change: Callable[[], None], *, timeout: float
) -> list[str]:
    """Run ``change``, which opens or closes a project, and return the messages about local copies
    of projects on a network drive it caused (the GUI shows them too). For the text being typed
    see :func:`replace_project`."""
    project = ctx.api.project

    def run() -> list[str]:
        before = len(project.notices)
        change()
        return [text for _level, text in project.notices[before:]]

    return replace_project(ctx, run, timeout=timeout)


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
    """``@tool(kind, open_world=..., queued=..., edits_project=...)``: see :func:`make_tool`."""

    def __call__(
        self,
        kind: ToolKind,
        *,
        open_world: bool = False,
        queued: bool = False,
        edits_project: bool = False,
    ) -> Callable[[Callable[..., T]], Callable[..., T]]: ...


def tool_annotations(kind: ToolKind, *, open_world: bool = False) -> ToolAnnotations:
    """The MCP annotations of a tool of ``kind`` (see :data:`ToolKind`); ``open_world`` for a tool
    that reaches the bus, the network or the internet."""
    return ToolAnnotations(
        read_only_hint=kind == "read",
        destructive_hint=kind == "destructive",
        open_world_hint=open_world,
    )


@dataclass
class _RevisionGuard:
    expected: str
    # A queue entry may finish before the caller resumes after enqueueing it.
    completed: str | None = None

    def check(self, current: str) -> None:
        if (self.completed or self.expected) != current:
            raise StaleProjectError(
                "The project changed since you read it. Read it again, then retry."
            )
        self.completed = None


_revision_guard: ContextVar[_RevisionGuard | None] = ContextVar(
    "revision_guard", default=None
)
_revision_parameter = inspect.Parameter(
    "expected_project_revision",
    inspect.Parameter.KEYWORD_ONLY,
    default=None,
    annotation=Annotated[
        str | None,
        Field(
            description="Refuse the edit if the project_revision from project_status has changed."
        ),
    ],
)


# The argument with which a tool that changes something only tells what it would change.
PREVIEW_ARGUMENT = "dry_run"


def _refuse_change(
    signature: inspect.Signature, args: tuple[Any, ...], kwargs: dict[str, Any]
) -> None:
    """Raise a ToolError, as clients may only read, unless the call is a preview."""
    preview = ""
    if PREVIEW_ARGUMENT in signature.parameters:
        call = signature.bind_partial(*args, **kwargs)
        call.apply_defaults()
        if call.arguments[PREVIEW_ARGUMENT] is True:
            return
        preview = f" A preview is possible, with {PREVIEW_ARGUMENT}=true."
    raise ToolError(
        "read only: the user has set the editor to let AI tools change nothing, neither the "
        f"project nor files, settings, the connection or devices.{preview} Do not look for a way "
        "around it: tell the user what you would change. Only they can allow it, in the editor's "
        "Settings window (AI/MCP, Read Only)."
    )


def make_tool(mcp: FastMCP, ctx: McpContext) -> ToolDecorator:
    """Return ``tool``: ``@tool(kind)`` registers a function as an MCP tool with uniform error
    translation, its annotations telling the client what it does (see :data:`ToolKind`).
    ``edits_project`` adds the optional expected_project_revision check to open-project edits.
    ``queued`` for a tool that starts an operation in the editor's operations queue: its result (a
    dict) gets the ``operation_id``, and its description says so.
    While clients may only read (the setting Read Only), a tool of another kind than "read" refuses
    every call but a preview (:data:`PREVIEW_ARGUMENT`).

    Expected service errors become :class:`ToolError` (a clean client-facing message); anything else
    propagates as an internal error. A text with a control character no project file can hold is
    refused, except by tools that only read.
    """

    def tool(
        kind: ToolKind,
        *,
        open_world: bool = False,
        queued: bool = False,
        edits_project: bool = False,
    ) -> Callable[[Callable[..., T]], Callable[..., T]]:
        # A bare ``@tool`` would pass the function as the kind and register nothing.
        if kind not in ("read", "write", "destructive"):
            raise TypeError(
                f'tool kind must be "read", "write" or "destructive", not {kind!r}'
            )
        annotations = tool_annotations(kind, open_world=open_world)

        def decorator(fn: Callable[..., T]) -> Callable[..., T]:
            signature = inspect.signature(fn)
            checked = kind != "read" and fn.__name__ not in _ANY_CHARACTER_TOOLS
            assert _revision_parameter.name not in signature.parameters, (
                f"{fn.__name__}: expected_project_revision is provided by edits_project=True"
            )

            @functools.wraps(fn)
            def wrapper(*args: Any, **kwargs: Any) -> T:
                # Log every tool call so the GUI log shows what the LLM is doing (secrets redacted).
                logged = _redact_args(fn.__name__, kwargs)
                ctx.log.info("tool call", tool=fn.__name__, args=logged)
                # A tool may delegate to another decorated tool (e.g. importing an MDT symbol).
                revision = None
                if (
                    edits_project
                    and (expected := kwargs.pop(_revision_parameter.name, None))
                    is not None
                ):
                    revision = _revision_guard.set(_RevisionGuard(expected))
                token = _started_operation.set(None)
                try:
                    if kind != "read" and ctx.read_only():
                        _refuse_change(signature, args, kwargs)
                    if checked:
                        for name, value in kwargs.items():
                            _check_characters(value, name)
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
                    if revision is not None:
                        _revision_guard.reset(revision)

            if edits_project:
                # FastMCP inspects the signature and Pydantic also looks up each type by name.
                wrapper.__annotations__ = {
                    **fn.__annotations__,
                    _revision_parameter.name: _revision_parameter.annotation,
                }
                wrapper.__dict__["__signature__"] = signature.replace(
                    parameters=[*signature.parameters.values(), _revision_parameter]
                )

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
