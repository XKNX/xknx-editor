"""The Configured Connections dialog: the KNXnet/IP tunnelling interfaces entered by their address
(see :mod:`.configured`), edited as a draft and taken over with OK, together with what was changed
elsewhere (over MCP) meanwhile; one of them can be the open
project's connection (its backbone's Bus Connection), set with OK too."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from imgui_bundle import imgui

from editor_gui import file_dialogs
from editor_gui.plugins.connection.configured import (
    PROTOCOLS,
    ConfiguredConnection,
    Conflict,
    Protocol,
    export_xml,
    find_same,
    host_error,
    host_valid,
    import_xml,
    merge_changes,
    merge_imported,
    unique_name,
)
from editor_gui.plugins.connection.strings import S
from editor_gui.strings import S as app_strings
from editor_gui.theme import status_color
from editor_gui.widgets.checkbox import checkbox
from editor_gui.widgets.combo import begin_combo, end_combo
from editor_gui.widgets.dialog import begin_dialog, dialog_buttons, end_dialog
from editor_gui.widgets.dpi import px
from editor_gui.widgets.flow import button_width, same_line_if_fits
from xknxeditor.proj.core.whole_file import write_whole

# Applied with OK: the connections, the one marked as the project's connection (None: none), and
# whether that marking changed.
OnApply = Callable[
    [list[ConfiguredConnection], ConfiguredConnection | None, bool], None
]

# What is stored now: the connections, and the project's connection.
Stored = tuple[Sequence[ConfiguredConnection], ConfiguredConnection | None]

_TITLE_ID = "###configured_connections"
_LIST_ROWS = 6


@dataclass
class _Entry:
    connection: ConfiguredConnection
    project: bool = False


def protocol_label(protocol: Protocol) -> str:
    """The protocol as offered: "Automatic", "UDP" or "TCP"."""
    return S.CONFIGURED_PROTOCOL_AUTO if protocol == "Auto" else protocol.upper()


def connection_label(connection: ConfiguredConnection) -> str:
    """A configured connection as listed: its name, its address and a chosen protocol."""
    protocol = (
        "" if connection.protocol == "Auto" else f" {connection.protocol.upper()}"
    )
    where = connection.endpoint or "-"
    name = connection.name or where
    return f"{name} ({where}{protocol})" if connection.name else f"{name}{protocol}"


def _conflict_text(conflict: Conflict) -> str:
    """What the window says about an entry changed both in it and elsewhere."""
    mine = connection_label(conflict.mine) if conflict.mine is not None else ""
    theirs = connection_label(conflict.theirs) if conflict.theirs is not None else ""
    if not mine:
        return S.CONFIGURED_LISTED_AGAIN.format(theirs=theirs)
    if not theirs:
        return S.CONFIGURED_DELETED_ELSEWHERE.format(mine=mine)
    return S.CONFIGURED_CHANGED_ELSEWHERE.format(mine=mine, theirs=theirs)


def _status_text(text: str, kind: str = "error") -> None:
    imgui.push_text_wrap_pos(0.0)
    imgui.text_colored(status_color(kind), text)
    imgui.pop_text_wrap_pos()


class ConfiguredConnectionsDialog:
    """The dialog's draft and its drawing. ``on_apply`` takes the result over (OK); ``notify``
    and ``warn`` show a toast; ``stored`` is what is stored now, to keep what was changed
    elsewhere while the window was open (None: nothing else changes it)."""

    def __init__(
        self,
        on_apply: OnApply,
        notify: Callable[[str], None] = lambda _t: None,
        warn: Callable[[str], None] = lambda _t: None,
        stored: Callable[[], Stored] | None = None,
    ) -> None:
        self._on_apply = on_apply
        self._notify = notify
        self._warn = warn
        self._stored = stored
        self._entries: list[_Entry] = []
        self._selected: int | None = None
        self._project_open = False
        self._initial_project: ConfiguredConnection | None = None
        # What was stored when the draft was made from it or last brought up to date.
        self._before: tuple[ConfiguredConnection, ...] = ()
        self._project_before: ConfiguredConnection | None = None
        # The entries changed here and elsewhere, by their keys, and what the window says.
        self._conflicts: dict[int, str] = {}
        self._open = False
        self._shown = False
        self._import_dialog: file_dialogs.OpenFileDialog | None = None
        # Counts the times it was opened; the one the import was started in.
        self._opened = 0
        self._import_opened = 0
        self._export_dialog: file_dialogs.SaveFileDialog | None = None

    # --- the draft --------------------------------------------------------------------------

    @property
    def is_open(self) -> bool:
        return self._open

    @property
    def connections(self) -> list[ConfiguredConnection]:
        return [entry.connection for entry in self._entries]

    @property
    def selected(self) -> int | None:
        return self._selected

    @property
    def project_connection(self) -> ConfiguredConnection | None:
        """The connection marked as the project's connection, None for none."""
        return next((e.connection for e in self._entries if e.project), None)

    @property
    def project_before(self) -> ConfiguredConnection | None:
        """The project's connection the draft was made from or last brought up to date with."""
        return self._project_before

    def open(
        self,
        connections: Sequence[ConfiguredConnection],
        project_connection: ConfiguredConnection | None,
        *,
        project_open: bool,
    ) -> None:
        """Start editing ``connections``; the first that is the same interface as the project's
        ``project_connection`` is marked as it. A project connection that is none of them is
        listed too (OK adds it)."""
        self._entries = [_Entry(c) for c in connections]
        self._project_open = project_open
        if project_open and project_connection is not None:
            index = find_same(self.connections, project_connection)
            if index is None:
                self._entries.append(_Entry(project_connection, project=True))
            else:
                self._entries[index].project = True
        self._initial_project = self.project_connection
        self._before = tuple(connections)
        self._project_before = project_connection
        self._conflicts = {}
        self._selected = 0 if self._entries else None
        self._opened += 1
        self._open = True

    def select(self, index: int | None) -> None:
        self._selected = (
            index if index is None or 0 <= index < len(self._entries) else None
        )

    def new(self) -> None:
        """Add a connection with the next free default name, and select it."""
        name = unique_name(
            S.CONFIGURED_DEFAULT_NAME, (c.name for c in self.connections)
        )
        self._entries.append(_Entry(ConfiguredConnection(name, "")))
        self._selected = len(self._entries) - 1

    def delete(self) -> None:
        """Delete the selected connection."""
        if self._selected is None:
            return
        del self._entries[self._selected]
        self._selected = (
            min(self._selected, len(self._entries) - 1) if self._entries else None
        )

    def update(self, **fields: object) -> None:
        """Change fields of the selected connection (name, host, port, protocol, use_nat)."""
        if self._selected is None:
            return
        entry = self._entries[self._selected]
        entry.connection = replace(entry.connection, **fields)  # pyright: ignore[reportArgumentType]

    def can_be_project_connection(self) -> bool:
        if self._selected is None or not self._project_open:
            return False
        return host_valid(self._entries[self._selected].connection.host)

    def toggle_project(self) -> None:
        """Make the selected connection the project's connection, or none when it is it."""
        if self._selected is None:
            return
        entry = self._entries[self._selected]
        if not entry.project and not self.can_be_project_connection():
            return
        marked = not entry.project
        for other in self._entries:
            other.project = False
        entry.project = marked

    def valid(self) -> bool:
        """Whether every connection has an address an interface can have."""
        return all(host_valid(c.host) for c in self.connections)

    def import_data(self, data: bytes) -> int:
        """Add the connections of a ``BusConnections`` file (see :func:`merge_imported`); how
        many were added. Raises ``ValueError`` for a file that is no XML."""
        imported = import_xml(data)
        merged, added = merge_imported(self.connections, imported)
        marked = {id(e.connection) for e in self._entries if e.project}
        self._entries = [_Entry(c, project=id(c) in marked) for c in merged]
        if self._selected is None and self._entries:
            self._selected = 0
        return added

    def export_data(self) -> bytes:
        return export_xml(self.connections)

    def _take_in_stored(self) -> bool:
        """Bring the draft up to date with what was changed elsewhere since it was opened;
        whether an entry was changed in both, which the window then says."""
        self._conflicts = {}
        if self._stored is None:
            return False
        stored, stored_project = self._stored()
        initial, marked = self._initial_project, self.project_connection
        toggled = (marked.key if marked is not None else None) != (
            initial.key if initial is not None else None
        )
        project_changed = stored_project != self._project_before
        if tuple(stored) == self._before and not project_changed:
            return False
        selected = (
            self._entries[self._selected].connection.key
            if self._selected is not None
            else None
        )
        merged, conflicts = merge_changes(
            self._before,
            self.connections,
            stored,
            used=[marked.key] if toggled and marked is not None else [],
        )
        # The project's connection as it is now, among the stored ones.
        if project_changed:
            index = (
                find_same(stored, stored_project)
                if stored_project is not None
                else None
            )
            initial = stored[index] if index is not None else None
        if not toggled:
            marked = initial
        elif marked is None and any(
            c.mine is None
            and c.theirs is not None
            and initial is not None
            and c.theirs.key == initial.key
            for c in conflicts
        ):
            marked = initial  # deleted here, and listed again
        self._entries = [_Entry(c) for c in merged]
        if marked is not None:
            for entry in self._entries:
                if entry.connection.key == marked.key:
                    entry.project = True
                    break
            else:
                # The same connection was added elsewhere too, or it is gone.
                same = next((e for e in self._entries if e.connection == marked), None)
                if same is not None:
                    same.project = True
        if not toggled and self.project_connection is None:
            initial = None  # deleted elsewhere: the project keeps its connection
        self._initial_project = initial
        self._before = tuple(stored)
        self._project_before = stored_project
        keys = [entry.connection.key for entry in self._entries]
        for conflict in conflicts:
            entry = conflict.mine or conflict.theirs
            assert entry is not None
            self._conflicts[entry.key] = _conflict_text(conflict)
        if self._conflicts:
            selected = next(iter(self._conflicts))
        self._selected = (
            keys.index(selected) if selected in keys else 0 if keys else None
        )
        return bool(conflicts)

    def apply(self) -> None:
        """Take the draft over (OK), with what was changed elsewhere meanwhile. When an entry
        was changed in both, the window stays open and says so; OK again takes it over."""
        if self._take_in_stored():
            return
        project = self.project_connection
        changed = project != self._initial_project
        self._on_apply(
            [
                # NAT is of UDP only: a choice hidden with TCP is not kept.
                replace(
                    c, host=c.host.strip(), use_nat=c.use_nat and c.protocol != "Tcp"
                )
                for c in self.connections
            ],
            project,
            changed,
        )
        self._open = False

    def cancel(self) -> None:
        self._open = False

    # --- drawing ----------------------------------------------------------------------------

    def render(self) -> None:
        self._poll_file_dialogs()
        title = f"{S.CONFIGURED_TITLE}{_TITLE_ID}"
        if self._open and not self._shown:
            imgui.open_popup(title)
            self._shown = True
        if not self._shown:
            return
        if not begin_dialog(title, width=520.0):
            self._shown = False
            self._open = False
            return
        if not self._open:
            imgui.close_current_popup()
            self._shown = False
            end_dialog()
            return
        self._render_list()
        self._render_problem()
        self._render_conflicts()
        self._render_actions()
        if self._selected is not None:
            imgui.separator()
            self._render_fields()
        choice = dialog_buttons(
            app_strings.BTN_OK, app_strings.BTN_CANCEL, enabled=[self.valid(), True]
        )
        if choice == 0:
            self.apply()
        elif choice == 1:
            self.cancel()
        end_dialog()

    def _render_list(self) -> None:
        if not self._entries:
            imgui.text_disabled(S.CONFIGURED_NONE)
            return
        rows = min(len(self._entries), _LIST_ROWS)
        height = rows * imgui.get_text_line_height_with_spacing() + px(8)
        if imgui.begin_child("##configured_list", imgui.ImVec2(-1, height)):
            for index, entry in enumerate(self._entries):
                label = connection_label(entry.connection)
                if entry.project:
                    label = f"{label}  [{S.CONFIGURED_PROJECT_TAG}]"
                if imgui.selectable(
                    f"{label}##configured_{index}", index == self._selected
                )[0]:
                    self._selected = index
        imgui.end_child()

    def _render_problem(self) -> None:
        """Why OK is off, when it is for a connection other than the selected one (whose fields
        say it)."""
        if (
            self._selected is not None
            and host_error(self._entries[self._selected].connection.host) is not None
        ):
            return
        for connection in self.connections:
            error = host_error(connection.host)
            if error is not None:
                _status_text(f"{connection_label(connection)}: {error}")
                return

    def _render_conflicts(self) -> None:
        """The entries that were changed both here and elsewhere, until they are deleted or OK
        is chosen."""
        keys = {connection.key for connection in self.connections}
        for key, text in self._conflicts.items():
            if key in keys:
                _status_text(text, "warning")

    def _render_actions(self) -> None:
        if imgui.button(f"{S.CONFIGURED_NEW}##configured_new"):
            self.new()
        same_line_if_fits(button_width(S.CONFIGURED_DELETE))
        imgui.begin_disabled(self._selected is None)
        if imgui.button(f"{S.CONFIGURED_DELETE}##configured_delete"):
            self.delete()
        imgui.end_disabled()
        same_line_if_fits(button_width(S.CONFIGURED_IMPORT))
        if imgui.button(f"{S.CONFIGURED_IMPORT}##configured_import"):
            self._import_opened = self._opened
            self._import_dialog = file_dialogs.open_file(
                S.CONFIGURED_IMPORT_TITLE, "", [S.CONFIGURED_FILE_FILTER, "*.xml"]
            )
        same_line_if_fits(button_width(S.CONFIGURED_EXPORT))
        imgui.begin_disabled(not self._entries)
        if imgui.button(f"{S.CONFIGURED_EXPORT}##configured_export"):
            self._export_dialog = file_dialogs.save_file(
                S.CONFIGURED_EXPORT_TITLE,
                "BusConnections.xml",
                [S.CONFIGURED_FILE_FILTER, "*.xml"],
            )
        imgui.end_disabled()

    def _render_fields(self) -> None:
        assert self._selected is not None
        connection = self._entries[self._selected].connection
        width = -1.0
        imgui.text(S.CONFIGURED_NAME)
        imgui.set_next_item_width(width)
        changed, name = imgui.input_text("##configured_name", connection.name)
        if changed:
            self.update(name=name)
        imgui.text(S.CONFIGURED_HOST)
        imgui.set_next_item_width(width)
        changed, host = imgui.input_text("##configured_host", connection.host)
        if changed:
            self.update(host=host.strip())
        error = host_error(connection.host)
        if error is not None:
            _status_text(error)
        imgui.text(S.CONFIGURED_PORT)
        imgui.set_next_item_width(px(140))
        changed, port = imgui.input_int("##configured_port", connection.port)
        if changed:
            self.update(port=min(max(port, 1), 65535))
        imgui.text(S.CONFIGURED_PROTOCOL)
        imgui.set_next_item_width(px(200))
        if begin_combo("##configured_protocol", protocol_label(connection.protocol)):
            for protocol in PROTOCOLS:
                if imgui.selectable(
                    f"{protocol_label(protocol)}##protocol_{protocol}",
                    protocol == connection.protocol,
                )[0]:
                    self.update(protocol=protocol)
            end_combo()
        if connection.protocol != "Tcp":
            changed, nat = checkbox(S.CONFIGURED_USE_NAT, connection.use_nat)
            if changed:
                self.update(use_nat=nat)
        marked = self._entries[self._selected].project
        allowed = self.can_be_project_connection()
        imgui.begin_disabled(not allowed and not marked)
        changed, _value = checkbox(S.CONFIGURED_USE_AS_PROJECT, marked)
        if changed:
            self.toggle_project()
        imgui.end_disabled()
        if not self._project_open:
            # why it is off, also on a touch screen
            imgui.push_text_wrap_pos(0.0)
            imgui.text_disabled(S.CONFIGURED_NO_PROJECT)
            imgui.pop_text_wrap_pos()

    def _poll_file_dialogs(self) -> None:
        if self._import_dialog is not None and self._import_dialog.ready():
            chosen = self._import_dialog.result()
            self._import_dialog = None
            if not self._open or self._import_opened != self._opened:
                chosen = []  # closed since: the draft it was for is gone
            for path in chosen[:1]:
                try:
                    added = self.import_data(Path(path).read_bytes())
                except (OSError, ValueError) as error:
                    self._warn(S.CONFIGURED_IMPORT_FAILED.format(error=error))
                else:
                    self._notify(S.CONFIGURED_IMPORTED(added))
        if self._export_dialog is not None and self._export_dialog.ready():
            dest = self._export_dialog.result()
            self._export_dialog = None
            if dest:
                path = Path(dest)
                if not path.suffix:
                    path = Path(file_dialogs.with_extension(dest, ".xml"))
                try:
                    write_whole(path, self.export_data())
                except OSError as error:
                    self._warn(S.CONFIGURED_EXPORT_FAILED.format(error=error))
                else:
                    self._notify(S.CONFIGURED_EXPORTED.format(name=path.name))
