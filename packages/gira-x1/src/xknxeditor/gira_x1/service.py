"""The logic of a Gira X1 (a .gpa project or an export of the X1) beside the KNX project.

The tools of ``gira_logic`` (an unchanged copy of gira-gpa-mcp) do the work: this service calls
them one at a time and keeps what the editor shows of the loaded logic.
"""

from __future__ import annotations

import io
import re
import threading
import xml.etree.ElementTree as ET
import zipfile
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from xknxeditor.app.integrations import Integration
from xknxeditor.gira_x1 import content as gpa_content
from xknxeditor.gira_x1.content import Archive, Content
from xknxeditor.gira_x1.edits import Edit, EditError

if TYPE_CHECKING:
    from types import ModuleType

    from xknxeditor.app.plugins.base import Logger
    from xknxeditor.gira_x1.gira_logic.edit import LogicEditor
    from xknxeditor.gira_x1.gira_logic.project import Project

type Handler = Callable[[dict[str, Any]], str]

# Writing to the X1 is left out: its upload is experimental.
LEFT_OUT = frozenset({"x1_upload", "x1_upload_confirm"})
# The tools that change what is loaded.
_CHANGING = frozenset({"load_project", "edit_logic", "save_project"})
# Tools that do not read the loaded logic. They run beside the others, as x1_logic_watch takes
# minutes.
_ON_THEIR_OWN = frozenset(
    {"dpt_info", "x1_logic_status", "x1_logic_page", "x1_logic_watch", "x1_read"}
)
# The copy keeps the loaded logic in a module variable: one call at a time, each with the state
# of its service.
_CALLS = threading.RLock()
_SEVERITIES = ("error", "warning", "info")
# The application of the Gira X1 in its product data, followed by its version.
_APPLICATION = "M-0008_A-F010-"


@dataclass(frozen=True)
class _Upstream:
    """The parts of the copy the editor uses but it leaves untyped."""

    server: ModuleType
    handlers: Mapping[str, Handler]
    schemas: list[dict[str, Any]]
    ga_table: Callable[[Project], list[dict[str, Any]]]
    validate: Callable[[Project], list[Any]]
    project: Callable[[bytes, str], Project]
    editor: Callable[[bytes, str], LogicEditor]


@cache
def _upstream() -> _Upstream:
    # Imported when first used: few sessions open the logic of an X1.
    from xknxeditor.gira_x1.gira_logic import (
        edit,
        knx,
        livepage,
        project,
        server,
        validate,
    )

    # The copy masks what it shows by its own list of names. It also takes the editor's, so
    # that every tool hides the same parameters, those read from the X1 included.
    known = cast("re.Pattern[str]", vars(livepage)["_SECRET_PORT"])
    names = f"{known.pattern}|{gpa_content.SECRET_NAME.pattern}"
    setattr(livepage, "_SECRET_PORT", re.compile(names, known.flags))  # noqa: B010
    masks = cast("list[re.Pattern[str]]", vars(livepage)["_MASKS"])
    masks.append(gpa_content.SECRET_PATH)
    return _Upstream(
        server,
        server.HANDLERS,  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType]
        server.TOOLS,  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType]
        knx.ga_table,  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType]
        validate.validate_project,  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType]
        project.Project,
        edit.LogicEditor,
    )


@cache
def tools() -> tuple[str, ...]:
    """The names of the tools of the copy the editor offers."""
    return tuple(name for name in _upstream().handlers if name not in LEFT_OUT)


@cache
def schemas() -> Mapping[str, dict[str, Any]]:
    """Name -> description and input schema of each tool of :func:`tools`."""
    offered = tools()
    return {
        str(entry["name"]): entry
        for entry in _upstream().schemas
        if entry["name"] in offered
    }


def is_gira_x1(app_id: str) -> bool:
    """Whether a device with this application is a Gira X1."""
    return app_id.startswith(_APPLICATION)


def is_protected(path: str) -> bool:
    """Whether the .gpa at ``path`` is protected by a password (its entries are encrypted)."""
    try:
        with zipfile.ZipFile(Path(path).expanduser()) as archive:
            return any(info.flag_bits & 0x1 for info in archive.infolist())
    except (OSError, zipfile.BadZipFile):
        return False


def _decrypted(path: str, password: str) -> bytes:
    """The archive at ``path`` without its password."""
    buffer = io.BytesIO()
    try:
        with (
            zipfile.ZipFile(Path(path).expanduser()) as source,
            zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as target,
        ):
            target.comment = source.comment
            for info in source.infolist():
                data = source.read(info, pwd=password.encode())
                plain = zipfile.ZipInfo(info.filename, info.date_time)
                plain.compress_type = zipfile.ZIP_DEFLATED
                target.writestr(plain, data)
    except NotImplementedError as exc:
        raise GiraLogicError(
            "the file is encrypted in a way that cannot be read"
        ) from exc
    except RuntimeError as exc:
        raise GiraLogicError("the password is wrong") from exc
    except (OSError, zipfile.BadZipFile) as exc:
        raise GiraLogicError(f"the file cannot be read: {exc}") from exc
    return buffer.getvalue()


class GiraLogicError(Exception):
    """A tool refused or failed; the text says why."""


@dataclass(frozen=True)
class LogicPage:
    id: str
    name: str
    # "active", "INACTIVE" (switched off) or "UNASSIGNED" (on no device, never sent to the X1)
    state: str
    nodes: int
    connections: int


@dataclass(frozen=True)
class Finding:
    severity: str  # error, warning or info
    code: str
    page: str
    node: str
    message: str


@dataclass(frozen=True)
class AddressUse:
    page: str
    node: str


@dataclass(frozen=True)
class LogicAddress:
    """A group address the running logic pages send on or are triggered by."""

    raw: int
    datapoints: tuple[str, ...]
    datapoint_types: tuple[str, ...]
    sends: tuple[AddressUse, ...]
    triggers: tuple[AddressUse, ...]


@dataclass(frozen=True)
class LogicProject:
    source: str
    project_id: str
    project_name: str
    pages: tuple[LogicPage, ...]
    findings: tuple[Finding, ...]
    # By raw group address, in address order.
    addresses: Mapping[int, LogicAddress]
    libraries: int
    unsaved_edits: int
    # The addresses of ``addresses``, and those the logic sends on.
    used: frozenset[int]
    sending: frozenset[int]
    # Data points, tiles, rooms, devices and timers beside the logic.
    content: Content
    # Opened with a password; it is saved without one.
    protected: bool


def raw_address(text: str) -> int:
    """The raw value of a three-level group address such as ``1/2/3``."""
    main, middle, sub = (int(part) for part in text.split("/"))
    return (main << 11) | (middle << 8) | sub


def _empty() -> dict[str, Any]:
    return {"prj": None, "editor": None}


def _uses(entries: object) -> tuple[AddressUse, ...]:
    rows = cast(list[dict[str, Any]], entries)
    return tuple(AddressUse(str(r["page"]), str(r["node"])) for r in rows)


def _snapshot(prj: Project, editor: LogicEditor, protected: bool) -> LogicProject:
    pages = tuple(
        LogicPage(p.id, p.name, p.state, len(p.nodes), len(p.connections))
        for p in sorted(prj.pages.values(), key=lambda p: p.name.casefold())
    )
    upstream = _upstream()
    issues = sorted(
        upstream.validate(prj),
        key=lambda i: (_SEVERITIES.index(i.severity), i.page, i.code),
    )
    findings = tuple(
        Finding(i.severity, i.code, i.page, i.node, i.message) for i in issues
    )
    addresses: dict[int, LogicAddress] = {}
    for row in upstream.ga_table(prj):
        raw = raw_address(str(row["ga"]))
        addresses[raw] = LogicAddress(
            raw,
            tuple(cast(list[str], row["datapoints"])),
            tuple(cast(list[str], row["dpt"])),
            _uses(row["logic_sends_here"]),
            _uses(row["logic_triggered_by_here"]),
        )
    return LogicProject(
        source=prj.source,
        project_id=prj.project_id,
        project_name=prj.project_name,
        pages=pages,
        findings=findings,
        addresses=addresses,
        libraries=len(prj.file_containers),
        unsaved_edits=len(editor.log) if editor.changes else 0,
        used=frozenset(addresses),
        sending=frozenset(raw for raw, a in addresses.items() if a.sends),
        content=gpa_content.read(editor.data, editor.changes, prj),
        protected=protected,
    )


def _parameters(prj: Project | None) -> set[tuple[str, str]]:
    """Name and value of every fixed parameter of the logic nodes."""
    if prj is None:
        return set()
    return {
        (port.name, port.value)
        for page in prj.pages.values()
        for node in page.nodes.values()
        for port in node.inputs
        if port.value
    }


def _given(arguments: Mapping[str, Any]) -> set[tuple[str, str]]:
    """Name and value of the parameters the operations of ``edit_logic`` set."""
    found: set[tuple[str, str]] = set()
    operations = arguments.get("operations")
    # The copy has not checked them yet.
    for op in cast(list[object], operations) if isinstance(operations, list) else []:
        values = (
            cast(dict[str, object], op).get("values") if isinstance(op, dict) else None
        )
        if isinstance(values, dict):
            given = cast(dict[object, object], values)
            found |= {(str(name), str(value)) for name, value in given.items()}
    return found


# A line of the comparison with the X1: the port, then its value in the project and on the X1.
_DIFFERS = re.compile(r"^( *value differs: .*\.([^.\n]*)) project=.*$", re.MULTILINE)


def _without_secrets(text: str, parameters: Iterable[tuple[str, str]]) -> str:
    """``text`` of the copy without the secret ones of ``parameters``.

    Most tools of the copy mask them. It lists those of an added node as they are (name=value),
    gives the values an enumeration knows in an error, and compares a value with an empty one on
    the X1.
    """
    # The longest first, as one value can begin with another.
    for name, value in sorted(parameters, key=lambda p: len(p[1]), reverse=True):
        shown = gpa_content.shown_value(name, value)
        if shown != value:
            text = text.replace(f"{name}={value}", f"{name}={shown}")
            text = text.replace(repr(value), repr(shown))
    return _DIFFERS.sub(
        lambda m: (
            f"{m[1]} (not shown)"
            if gpa_content.shown_value(m[2], "x") == "***"
            else m[0]
        ),
        text,
    )


class GiraX1Service(Integration):
    """The loaded logic, read on any thread; changed through :meth:`call`."""

    name = "gira_x1"
    label = "Gira X1"

    def __init__(self, wake: Callable[[], None] = lambda: None) -> None:
        self._state: dict[str, Any] = _empty()
        # The editor of a file opened with its password.
        self._protected: object | None = None
        # Counts the KNX projects closed, so a load that began before is not kept.
        self._generation = 0
        self._wake = wake
        self._log: Logger | None = None
        # Replaced as a whole after each change.
        self.project: LogicProject | None = None
        # The numbers of unsaved edits lost as the KNX project closed, until the GUI tells.
        self.lost_edits: list[int] = []

    def set_logger(self, log: Logger) -> None:
        self._log = log

    def uses(self) -> frozenset[int]:
        project = self.project
        return project.used if project is not None else frozenset()

    def senders(self) -> frozenset[int]:
        project = self.project
        return project.sending if project is not None else frozenset()

    def call(self, tool: str, arguments: Mapping[str, Any]) -> str:
        """Run a tool of :func:`tools` with the arguments of its input schema; its text answer.

        Raises :class:`GiraLogicError` with the tool's reason when it refuses or fails.
        """
        if tool not in tools():
            raise KeyError(f"unknown tool {tool!r}")
        upstream = _upstream()
        handler = upstream.handlers[tool]
        if tool in _ON_THEIR_OWN:
            return self._run(tool, handler, arguments)
        with _CALLS:
            vars(upstream.server)["_state"] = self._state
            try:
                text = self._run(tool, handler, arguments)
            finally:
                # Nothing of the logic stays in the copy's module after the call.
                vars(upstream.server)["_state"] = _empty()
                if tool in _CHANGING:
                    self._refresh()
            return text

    def _run(self, tool: str, handler: Handler, arguments: Mapping[str, Any]) -> str:
        # An added node can be changed or deleted again by a later operation of the same call.
        secrets = _parameters(self._state["prj"])
        if tool == "edit_logic":
            secrets |= _given(arguments)
        try:
            text = handler(dict(arguments))
        except Exception as exc:
            # The tool's own error handling: every failure is a reason for the caller.
            reason = _without_secrets(f"{type(exc).__name__}: {exc}", secrets)
            raise GiraLogicError(reason) from exc
        text = _without_secrets(text, secrets | _parameters(self._state["prj"]))
        if self._log is not None and tool in _CHANGING:
            self._log.info("gira logic changed", tool=tool, result=text.splitlines()[0])
        return text

    def _refresh(self) -> None:
        prj = cast("Project | None", self._state["prj"])
        editor = cast("LogicEditor | None", self._state["editor"])
        if prj is None or editor is None:
            return
        try:
            project = _snapshot(prj, editor, editor is self._protected)
        except Exception as exc:
            # Nothing of the logic is shown rather than what it was before the change.
            self.project = None
            self._wake()
            raise GiraLogicError(
                f"the loaded logic cannot be read: {type(exc).__name__}: {exc}"
            ) from exc
        self.project = project
        self._wake()

    def close(self) -> None:
        """Forget the loaded logic, as the KNX project it is beside closes."""
        with _CALLS:
            project = self.project
            self._state = _empty()
            self._protected = None
            self._generation += 1
            self.project = None
        if project is None:
            return
        if project.unsaved_edits:
            self.lost_edits.append(project.unsaved_edits)
            if self._log is not None:
                self._log.warning(
                    "gira logic closed with unsaved edits", edits=project.unsaved_edits
                )
        self._wake()

    def load(
        self,
        source: str,
        *,
        discard_changes: bool = False,
        password: str | None = None,
        seen: LogicProject | None = None,
    ) -> str:
        """Load a .gpa file or an X1 export (a path), or ``"x1"`` for the X1's own export.

        A file protected by a password needs ``password``; it is kept without it. With ``seen``
        (the logic the user agreed to discard), it is refused if the logic changed since.
        """
        generation = self._generation
        if password is None:
            if source.strip().lower() != "x1" and is_protected(source):
                raise GiraLogicError(
                    "the file is protected by a password; open it in the Gira X1 tab of the "
                    "device editor"
                )
            with _CALLS:
                self._still_wanted(generation, seen)
                text = self.call(
                    "load_project",
                    {"source": source, "discard_changes": discard_changes},
                )
                self._protected = None
            return text
        data = _decrypted(source, password)
        upstream = _upstream()
        with _CALLS:
            self._still_wanted(generation, seen)
            editor = cast("LogicEditor | None", self._state["editor"])
            if editor is not None and editor.changes and not discard_changes:
                raise GiraLogicError(
                    "There are unsaved edits. Save them first, or discard them."
                )
            try:
                prj = upstream.project(data, source)
            except Exception as exc:
                raise GiraLogicError(f"{type(exc).__name__}: {exc}") from exc
            editor = upstream.editor(data, source)
            self._state = {"prj": prj, "editor": editor}
            self._protected = editor
            self._refresh()
        return (
            f"Loaded {source}: project {prj.project_id}, {len(prj.pages)} logic pages."
        )

    def _still_wanted(self, generation: int, seen: LogicProject | None) -> None:
        if generation != self._generation:
            raise GiraLogicError("the KNX project closed while the logic was loading")
        if seen is not None and self.project is not seen:
            raise GiraLogicError(
                "the logic changed while it was asked whether to discard its edits; open the "
                "file again"
            )

    def change(
        self, make: Callable[[Archive, Content], Edit], *, dry_run: bool = False
    ) -> Edit:
        """Lay the entries of an edit of the data points or tiles over the loaded project.

        ``make`` reads the archive with its unsaved edits; with ``dry_run`` nothing changes.
        Raises :class:`GiraLogicError` when nothing is loaded or the edit is refused.
        """
        with _CALLS:
            editor = cast("LogicEditor | None", self._state["editor"])
            project = self.project
            if editor is None or project is None:
                raise GiraLogicError("no Gira logic is loaded")
            try:
                edit = make(Archive(editor.data, editor.changes), project.content)
            except (EditError, gpa_content.NotFound) as exc:
                raise GiraLogicError(str(exc)) from exc
            if dry_run or not edit.entries:
                return edit
            for name, data in edit.entries.items():
                if data is not None and name.endswith((".xml", ".assoc")):
                    try:
                        ET.fromstring(data)
                    except ET.ParseError as exc:
                        raise GiraLogicError(
                            f"{name} would not be valid: {exc}"
                        ) from exc
            before, logged, prj = (
                dict(editor.changes),
                len(editor.log),
                self._state["prj"],
            )
            editor.changes.update(edit.entries)
            editor.log.extend(edit.messages)
            try:
                self._state["prj"] = editor.project()
                self._refresh()
            except Exception as exc:
                # The project stays as it was before the edit.
                editor.changes.clear()
                editor.changes.update(before)
                del editor.log[logged:]
                self._state["prj"] = prj
                self.project = project
                self._wake()
                raise GiraLogicError(f"the edit was not made: {exc}") from exc
            if self._log is not None:
                self._log.info("gira project changed", results=edit.messages)
        return edit

    def archive(self) -> Archive:
        """The entries of the loaded project with its unsaved edits laid over them."""
        with _CALLS:
            editor = cast("LogicEditor | None", self._state["editor"])
            if editor is None:
                raise GiraLogicError("no Gira logic is loaded")
            return Archive(editor.data, editor.changes)

    def save(self, path: str) -> str:
        """Write the edited logic to a new .gpa or .zip file; never overwrites one."""
        return self.call("save_project", {"path": path})
