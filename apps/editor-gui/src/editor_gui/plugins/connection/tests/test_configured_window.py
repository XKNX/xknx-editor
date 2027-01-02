"""The Configured Connections window used with mouse and keyboard: what each action changes in the
draft, what OK stores and what Cancel, Escape and the close button leave; its files; and the
project and the interface a stored connection is used for."""

from __future__ import annotations

from collections.abc import Callable, Coroutine, Iterator
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock

import pytest
from imgui_bundle import imgui
from imgui_bundle.imgui import internal
from xknx.io.connection import ConnectionType

from editor_gui.plugins.connection import configured_ui
from editor_gui.plugins.connection.configured_ui import (
    ConfiguredConnectionsDialog,
    connection_label,
)
from editor_gui.plugins.connection.plugin import ConnectionPlugin, ConnectionState
from editor_gui.plugins.connection.strings import S
from editor_gui.strings import S as app_strings
from xknxeditor.app import settings as app_settings
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.connection import session as session_module
from xknxeditor.app.plugins.connection.configured import (
    ConfiguredConnection,
    export_xml,
)
from xknxeditor.app.plugins.connection.messages import S as M
from xknxeditor.app.plugins.connection.tests.editor_session import editor_session
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService

_HOME = ConfiguredConnection("Home", "192.0.2.1")
_SITE = ConfiguredConnection("Brücktal", "192.0.2.2", 3700, "Udp", use_nat=True)
_SHOP = ConfiguredConnection("Shop", "shop.example.com", protocol="Tcp")
_ALL = [_HOME, _SITE, _SHOP]

_NAME = "##configured_name"
_HOST = "##configured_host"
_PORT = "##configured_port"
_PROTOCOL = "##configured_protocol"
_NEW = f"{S.CONFIGURED_NEW}##configured_new"
_DELETE = f"{S.CONFIGURED_DELETE}##configured_delete"
_IMPORT = f"{S.CONFIGURED_IMPORT}##configured_import"
_EXPORT = f"{S.CONFIGURED_EXPORT}##configured_export"
_TITLE = f"{S.CONFIGURED_TITLE}###configured_connections"


class _Window:
    """Draws a window frame by frame and uses it as a user does: clicks at the place of an item
    of the last frame, and typing."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.render: Callable[[], None] = lambda: None
        # The place of each item, by its label, and the texts of the last frame.
        self.items: dict[str, tuple[float, float]] = {}
        self.texts: list[str] = []
        for module, name in (
            (imgui, "button"),
            (imgui, "selectable"),
            (imgui, "menu_item"),
            (imgui, "input_text"),
            (imgui, "input_int"),
            (configured_ui, "begin_combo"),
            (configured_ui, "checkbox"),
        ):
            monkeypatch.setattr(module, name, self._noting(getattr(module, name)))
        for name in ("text_colored", "text_disabled", "text_wrapped"):
            monkeypatch.setattr(imgui, name, self._reading(getattr(imgui, name)))

    def _noting(self, real: Callable[..., Any]) -> Callable[..., Any]:
        def item(label: str, *args: Any, **kwargs: Any) -> Any:
            low = imgui.get_cursor_screen_pos()
            result = real(label, *args, **kwargs)
            if real.__name__ != "begin_combo":
                low = imgui.get_item_rect_min()
            self.items[label] = (low.x + 8, low.y + 8)
            return result

        return item

    def _reading(self, real: Callable[..., Any]) -> Callable[..., Any]:
        def text(*args: Any) -> None:
            self.texts.append(args[-1])
            real(*args)

        return text

    def frames(self, count: int = 3) -> None:
        for _ in range(count):
            self.items.clear()
            self.texts.clear()
            imgui.new_frame()
            self.render()
            imgui.end_frame()

    def click_at(self, x: float, y: float) -> None:
        io = imgui.get_io()
        io.add_mouse_pos_event(x, y)
        self.frames(2)
        io.add_mouse_button_event(0, True)
        self.frames(2)
        io.add_mouse_button_event(0, False)
        # Long enough that the next click is no double click.
        self.frames(20)

    def click(self, label: str) -> None:
        self.click_at(*self.items[label])

    def key(self, key: imgui.Key, modifier: imgui.Key | None = None) -> None:
        io = imgui.get_io()
        for down in (True, False):
            if modifier is not None:
                io.add_key_event(modifier, down)
            io.add_key_event(key, down)
            self.frames(2)

    def enter(self, label: str, text: str) -> None:
        """Replace the text of a field."""
        self.click(label)
        self.key(imgui.Key.a, imgui.Key.mod_ctrl)
        self.key(imgui.Key.delete)
        imgui.get_io().add_input_characters_utf8(text)
        # Until the window, which grew or shrank by the line saying what is wrong, is in place.
        self.frames(10)

    def choose(self, connection: ConfiguredConnection, index: int) -> None:
        self.click(f"{connection_label(connection)}##configured_{index}")

    def choose_protocol(self, protocol: str) -> None:
        self.click(_PROTOCOL)
        label = configured_ui.protocol_label(cast(Any, protocol))
        self.click(f"{label}##protocol_{protocol}")

    def close(self, way: str) -> None:
        if way == "cancel":
            self.click(app_strings.BTN_CANCEL)
        elif way == "escape":
            self.key(imgui.Key.escape)
        else:
            bar = internal.find_window_by_name(_TITLE).title_bar_rect()
            middle = (bar.max.y - bar.min.y) / 2
            self.click_at(bar.max.x - middle, bar.min.y + middle)

    def ok(self) -> None:
        self.click(app_strings.BTN_OK)


@pytest.fixture
def window(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Window]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(900, 750)
    io.delta_time = 0.05
    io.config_mac_osx_behaviors = False
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield _Window(monkeypatch)
    imgui.destroy_context(ctx)


class _Opened:
    """The open window with ``connections``: what OK took over, and the toasts."""

    def __init__(
        self,
        window: _Window,
        connections: list[ConfiguredConnection],
        project: ConfiguredConnection | None = None,
        *,
        project_open: bool = True,
    ) -> None:
        self.applied: list[Any] = []
        self.notices: list[str] = []
        self.warnings: list[str] = []
        self.dialog = ConfiguredConnectionsDialog(
            lambda *args: self.applied.append(args),
            self.notices.append,
            self.warnings.append,
        )
        self.dialog.open(connections, project, project_open=project_open)
        window.render = self.dialog.render
        window.frames(5)


# --- new, change, delete -------------------------------------------------------------------


@pytest.mark.parametrize("index", [0, 1, 2])
def test_each_field_changes_only_the_chosen_connection(
    window: _Window, index: int
) -> None:
    opened = _Opened(window, _ALL)
    window.choose(_ALL[index], index)
    window.enter(_NAME, "Büro")
    window.enter(_HOST, "192.0.2.99")
    window.enter(_PORT, "4000")
    assert opened.applied == []
    window.ok()
    changed = replace(_ALL[index], name="Büro", host="192.0.2.99", port=4000)
    expected = [changed if i == index else c for i, c in enumerate(_ALL)]
    assert opened.applied == [(expected, None, False)]
    assert not opened.dialog.is_open


def test_choosing_another_connection_while_typing_keeps_both_apart(
    window: _Window,
) -> None:
    opened = _Opened(window, _ALL)
    window.enter(_NAME, "First")
    # Still in the name field: the next click goes to the second connection, then to its name.
    window.choose(_SITE, 1)
    window.enter(_NAME, "Second")
    window.click(_NEW)
    window.enter(_HOST, "192.0.2.50")
    window.ok()
    ((connections, _project, _changed),) = opened.applied
    assert connections == [
        replace(_HOME, name="First"),
        replace(_SITE, name="Second"),
        _SHOP,
        ConfiguredConnection(M.CONFIGURED_DEFAULT_NAME, "192.0.2.50"),
    ]


@pytest.mark.parametrize("index", [0, 1, 2])
def test_delete_removes_only_the_chosen_connection(window: _Window, index: int) -> None:
    opened = _Opened(window, _ALL)
    window.choose(_ALL[index], index)
    window.click(_DELETE)
    assert opened.applied == []
    window.ok()
    expected = [c for i, c in enumerate(_ALL) if i != index]
    assert opened.applied == [(expected, None, False)]


def test_connections_of_the_same_name_are_kept_apart(window: _Window) -> None:
    twin = replace(_HOME, host="192.0.2.7")
    opened = _Opened(window, [_HOME, twin])
    window.choose(twin, 1)
    window.enter(_PORT, "4000")
    window.ok()
    assert opened.applied == [([_HOME, replace(twin, port=4000)], None, False)]


def test_all_deleted_leaves_an_empty_list_with_nothing_to_delete_or_export(
    window: _Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    saves: list[Any] = []
    monkeypatch.setattr(
        configured_ui.file_dialogs, "save_file", lambda *args: saves.append(args)
    )
    opened = _Opened(window, [_HOME])
    window.click(_DELETE)
    assert S.CONFIGURED_NONE in window.texts
    assert _NAME not in window.items
    window.click(_DELETE)
    window.click(_EXPORT)
    assert saves == []
    window.ok()
    assert opened.applied == [([], None, False)]


@pytest.mark.parametrize("way", ["cancel", "escape", "close"])
@pytest.mark.parametrize("action", ["new", "change", "delete", "project"])
def test_closing_without_ok_changes_nothing(
    window: _Window, way: str, action: str
) -> None:
    opened = _Opened(window, _ALL, _HOME)
    if action == "new":
        window.click(_NEW)
    elif action == "change":
        window.choose_protocol("Tcp")
    elif action == "delete":
        window.click(_DELETE)
    else:
        window.click(S.CONFIGURED_USE_AS_PROJECT)
    assert (opened.dialog.connections, opened.dialog.project_connection) != (
        _ALL,
        _HOME,
    )
    window.close(way)
    assert not opened.dialog.is_open
    assert not imgui.is_popup_open("", imgui.PopupFlags_.any_popup)
    assert opened.applied == []
    # Opened again it starts from what is stored.
    opened.dialog.open(_ALL, _HOME, project_open=True)
    window.frames(5)
    assert opened.dialog.connections == _ALL
    window.ok()
    assert opened.applied == [(_ALL, _HOME, False)]


# --- protocol, NAT, port, address ----------------------------------------------------------


@pytest.mark.parametrize("protocol", ["Auto", "Udp", "Tcp"])
def test_nat_is_offered_and_kept_only_where_udp_can_be_used(
    window: _Window, protocol: str
) -> None:
    opened = _Opened(window, [_SITE, _HOME])
    window.choose_protocol(protocol)
    udp = protocol != "Tcp"
    assert (S.CONFIGURED_USE_NAT in window.items) is udp
    window.ok()
    expected = replace(_SITE, protocol=cast(Any, protocol), use_nat=udp)
    assert opened.applied == [([expected, _HOME], None, False)]


def test_nat_is_set_for_the_chosen_connection(window: _Window) -> None:
    opened = _Opened(window, [_HOME, _SITE])
    window.click(S.CONFIGURED_USE_NAT)
    window.choose(_SITE, 1)
    window.click(S.CONFIGURED_USE_NAT)
    window.ok()
    assert opened.applied == [
        ([replace(_HOME, use_nat=True), replace(_SITE, use_nat=False)], None, False)
    ]


@pytest.mark.parametrize(("typed", "kept"), [("0", 1), ("-5", 1), ("70000", 65535)])
def test_a_port_out_of_range_becomes_the_nearest_one(
    window: _Window, typed: str, kept: int
) -> None:
    opened = _Opened(window, [_HOME])
    window.enter(_PORT, typed)
    window.ok()
    assert opened.applied == [([replace(_HOME, port=kept)], None, False)]


@pytest.mark.parametrize(
    ("host", "reason"),
    [
        ("", M.CONFIGURED_HOST_INVALID),
        ("192.0.2", M.CONFIGURED_HOST_INVALID),
        ("0.0.0.0", M.CONFIGURED_HOST_INVALID),
        ("192.0.2.1:3672", M.CONFIGURED_HOST_INVALID),
        ("224.0.23.12", M.CONFIGURED_HOST_MULTICAST),
        ("fe80::1", M.CONFIGURED_HOST_IPV6),
    ],
)
def test_an_address_no_interface_can_have_is_not_stored(
    window: _Window, host: str, reason: str
) -> None:
    opened = _Opened(window, [_HOME, _SITE])
    window.enter(_HOST, host)
    assert reason in window.texts
    window.ok()
    window.key(imgui.Key.enter)
    assert opened.applied == []
    # Said for another chosen connection too, with the name of the one meant.
    window.choose(replace(_HOME, host=host), 0)
    window.choose(_SITE, 1)
    label = connection_label(replace(_HOME, host=host))
    assert window.texts == [f"{label}: {reason}"]
    window.ok()
    assert opened.applied == []
    window.choose(replace(_HOME, host=host), 0)
    window.enter(_HOST, "192.0.2.8")
    assert window.texts == []
    window.ok()
    assert opened.applied == [([replace(_HOME, host="192.0.2.8"), _SITE], None, False)]


# --- files ---------------------------------------------------------------------------------


class _Files:
    """The file dialogs: answered with ``path`` once ``ready``."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.path = ""
        self.ready = True
        dialogs = configured_ui.file_dialogs
        monkeypatch.setattr(dialogs, "open_file", lambda *_a: self._dialog(True))
        monkeypatch.setattr(dialogs, "save_file", lambda *_a: self._dialog(False))

    def _dialog(self, several: bool) -> Any:
        def result() -> Any:
            if several:
                return [self.path] if self.path else []
            return self.path

        return SimpleNamespace(ready=lambda: self.ready, result=result)


@pytest.fixture
def files(monkeypatch: pytest.MonkeyPatch) -> _Files:
    return _Files(monkeypatch)


def test_exported_connections_are_the_same_imported_again(
    window: _Window, files: _Files, tmp_path: Path
) -> None:
    connections = [
        *_ALL,
        ConfiguredConnection("Größe; \"A\" = 'ß' <&> 東京", "192.0.2.4", 1),
        ConfiguredConnection("", "192.0.2.5", 65535, use_nat=True),
    ]
    files.path = str(tmp_path / "Übergabe.xml")
    opened = _Opened(window, connections)
    window.click(_EXPORT)
    assert opened.notices == [S.CONFIGURED_EXPORTED.format(name="Übergabe.xml")]
    again = _Opened(window, [])
    window.click(_IMPORT)
    assert again.notices == [S.CONFIGURED_IMPORTED(len(connections))]
    assert again.applied == []
    window.ok()
    assert again.applied == [(connections, None, False)]


def test_import_adds_to_the_connections_there_are(
    window: _Window, files: _Files, tmp_path: Path
) -> None:
    other = ConfiguredConnection("Home", "192.0.2.9")
    path = tmp_path / "in.xml"
    path.write_bytes(export_xml([_SITE, other, _SHOP]))
    files.path = str(path)
    opened = _Opened(window, [_HOME, _SITE], _SITE)
    window.click(_IMPORT)
    window.ok()
    assert opened.notices == [S.CONFIGURED_IMPORTED(2)]
    assert opened.applied == [
        ([_HOME, _SITE, replace(other, name="Home (1)"), _SHOP], _SITE, False)
    ]


@pytest.mark.parametrize(
    "data",
    [
        b"",
        export_xml(_ALL)[:-40],
        b"PK\x03\x04no xml",
        b'<?xml version="1.0" encoding="nonsense"?><BusConnections/>',
        b'<?xml version="1.0" encoding="utf-32"?><BusConnections/>',
        None,
    ],
    ids=["empty", "cut-off", "zip", "unknown-encoding", "wrong-encoding", "missing"],
)
def test_a_file_that_cannot_be_read_changes_nothing_and_says_so(
    window: _Window, files: _Files, tmp_path: Path, data: bytes | None
) -> None:
    path = tmp_path / "in.xml"
    if data is not None:
        path.write_bytes(data)
    files.path = str(path)
    opened = _Opened(window, [_HOME, _SITE], _SITE)
    window.click(_IMPORT)
    (warning,) = opened.warnings
    assert warning.startswith(S.CONFIGURED_IMPORT_FAILED.format(error=""))
    assert opened.notices == []
    window.ok()
    assert opened.applied == [([_HOME, _SITE], _SITE, False)]


def test_another_xml_file_adds_nothing_and_says_so(
    window: _Window, files: _Files, tmp_path: Path
) -> None:
    path = tmp_path / "in.xml"
    path.write_bytes(b'<KNX><Project Name="Home" HostAddress="192.0.2.77"/></KNX>')
    files.path = str(path)
    opened = _Opened(window, [_HOME])
    window.click(_IMPORT)
    assert opened.notices == [S.CONFIGURED_IMPORTED(0)]
    window.ok()
    assert opened.applied == [([_HOME], None, False)]


@pytest.mark.parametrize("reopened", [False, True])
def test_a_file_chosen_after_the_window_closed_is_not_imported(
    window: _Window, files: _Files, tmp_path: Path, reopened: bool
) -> None:
    path = tmp_path / "in.xml"
    path.write_bytes(export_xml([_SHOP]))
    files.path, files.ready = str(path), False
    opened = _Opened(window, [_HOME])
    window.click(_IMPORT)
    window.close("cancel")
    if reopened:
        opened.dialog.open([_SITE], None, project_open=False)
        window.frames(5)
    files.ready = True
    window.frames()
    assert opened.notices == [] and opened.warnings == []
    assert opened.dialog.connections == ([_SITE] if reopened else [_HOME])


def test_canceled_file_dialogs_do_nothing(window: _Window, files: _Files) -> None:
    opened = _Opened(window, [_HOME])
    window.click(_IMPORT)
    window.click(_EXPORT)
    assert opened.notices == [] and opened.warnings == []
    assert opened.dialog.connections == [_HOME]


def test_a_failed_export_says_so(
    window: _Window, files: _Files, tmp_path: Path
) -> None:
    files.path = str(tmp_path / "missing" / "out.xml")
    opened = _Opened(window, [_HOME])
    window.click(_EXPORT)
    (warning,) = opened.warnings
    assert warning.startswith(S.CONFIGURED_EXPORT_FAILED.format(error=""))
    assert opened.notices == []


# --- the project's connection --------------------------------------------------------------


def test_without_a_project_the_choice_for_it_is_off(window: _Window) -> None:
    opened = _Opened(window, [_HOME], project_open=False)
    assert S.CONFIGURED_NO_PROJECT in window.texts
    window.click(S.CONFIGURED_USE_AS_PROJECT)
    assert opened.dialog.project_connection is None
    window.ok()
    assert opened.applied == [([_HOME], None, False)]


@pytest.fixture
def project(tmp_path: Path) -> Iterator[ProjectService]:
    service = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    service.set_logger(Logger(LogService(), "project"))
    service.new(tmp_path / "p.xknx")
    yield service
    service.close()


@pytest.fixture
def plugin(
    project: ProjectService,
    window: _Window,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Any:
    """The connection of the editor with the open project; what it would run on the bus is kept
    in ``started``, its warnings in ``warnings``."""
    monkeypatch.setattr(app_settings, "config_dir", lambda: tmp_path)
    api = MagicMock()
    api.project = project
    api.connection.busmonitor_active = False
    warnings: list[str] = []
    api.tell_refused = warnings.append
    connection = cast(Any, ConnectionPlugin(editor_session(api)))
    connection.session._state = ConnectionState.DISCONNECTED
    connection.warnings = warnings
    started: list[Coroutine[Any, Any, None]] = []
    connection.started = started
    connection.session._run_async = started.append
    connection.session.set_configured_connections(_ALL)
    window.render = connection._render_configured_dialog
    return connection


def _open(plugin: Any, window: _Window) -> None:
    plugin.open_configured_connections()
    window.frames(5)


def _bus(project: ProjectService) -> str | None:
    bus = project.backbone_bus_connection()
    return bus[0] if bus is not None else None


def test_the_project_connection_is_set_and_removed_in_one_undo_step_each(
    plugin: Any, window: _Window, project: ProjectService
) -> None:
    before = len(project.history())
    _open(plugin, window)
    window.choose(_SITE, 1)
    window.click(S.CONFIGURED_USE_AS_PROJECT)
    assert _bus(project) is None
    window.ok()
    assert _bus(project) == _SITE.to_parameter()
    assert len(project.history()) == before + 1
    # OK without a change is no step.
    _open(plugin, window)
    window.ok()
    assert len(project.history()) == before + 1
    _open(plugin, window)
    window.click(
        f"{connection_label(_SITE)}  [{S.CONFIGURED_PROJECT_TAG}]##configured_1"
    )
    window.click(S.CONFIGURED_USE_AS_PROJECT)
    window.ok()
    assert _bus(project) is None
    assert len(project.history()) == before + 2
    assert project.undo()
    assert _bus(project) == _SITE.to_parameter()
    assert project.undo()
    assert _bus(project) is None
    assert plugin.session.configured_connections == _ALL


def test_a_deleted_project_connection_leaves_the_project_without_one(
    plugin: Any, window: _Window, project: ProjectService
) -> None:
    plugin.session.set_project_connection(_HOME)
    before = len(project.history())
    _open(plugin, window)
    window.click(_DELETE)
    assert not any(S.CONFIGURED_PROJECT_TAG in label for label in window.items)
    window.ok()
    assert plugin.session.configured_connections == [_SITE, _SHOP]
    assert _bus(project) is None
    assert len(project.history()) == before + 1
    assert project.undo()
    assert _bus(project) == _HOME.to_parameter()


def test_deleting_another_connection_leaves_the_project_alone(
    plugin: Any, window: _Window, project: ProjectService
) -> None:
    plugin.session.set_project_connection(_HOME)
    before = len(project.history())
    _open(plugin, window)
    window.choose(_SITE, 1)
    window.click(_DELETE)
    window.ok()
    assert plugin.session.configured_connections == [_HOME, _SHOP]
    assert _bus(project) == _HOME.to_parameter()
    assert len(project.history()) == before


@pytest.mark.parametrize("then", ["another", "closed", "saved-as"])
def test_only_the_project_the_window_was_opened_for_is_changed(
    plugin: Any,
    window: _Window,
    project: ProjectService,
    tmp_path: Path,
    then: str,
) -> None:
    _open(plugin, window)
    window.click(S.CONFIGURED_USE_AS_PROJECT)
    window.choose(_SHOP, 2)
    window.click(_DELETE)
    # Over MCP, while the window is open.
    if then == "another":
        project.new(tmp_path / "other.xknx")
    elif then == "closed":
        project.close()
    else:
        project.save_as(tmp_path / "copy.xknx")
    window.ok()
    # The connections are of the editor, not of the project.
    assert plugin.session.configured_connections == [_HOME, _SITE]
    if then == "saved-as":
        assert _bus(project) == _HOME.to_parameter()
        assert plugin.warnings == []
    else:
        assert not project.is_open or _bus(project) is None
        assert plugin.warnings == [S.CONFIGURED_PROJECT_CHANGED]
        assert not project.is_open or not project.history()


# --- changed elsewhere while the window is open ----------------------------------------------


def _over_mcp(plugin: Any, index: int, **fields: Any) -> None:
    """Change an entry, as ``connection_update_configured`` does."""
    connections = plugin.session.configured_connections
    old = connections[index]
    connections[index] = replace(old, **fields)
    project = plugin.session.project_connection()
    plugin.session.set_configured_connections(connections)
    if project is not None and old.same_interface(project):
        plugin.session.set_project_connection(connections[index])


def _delete_over_mcp(plugin: Any, index: int) -> None:
    connections = plugin.session.configured_connections
    del connections[index]
    plugin.session.set_configured_connections(connections)


_NEW_ONE = ConfiguredConnection("New", "192.0.2.60")


def test_what_was_changed_elsewhere_is_kept_on_ok(plugin: Any, window: _Window) -> None:
    _open(plugin, window)
    window.enter(_NAME, "Mine")
    plugin.session.add_configured_connection(_NEW_ONE)
    _over_mcp(plugin, 1, port=4000)
    _delete_over_mcp(plugin, 2)
    window.ok()
    assert not plugin._configured_dialog.is_open
    assert plugin.session.configured_connections == [
        replace(_HOME, name="Mine"),
        replace(_SITE, port=4000),
        _NEW_ONE,
    ]


def test_ok_without_a_change_keeps_what_was_changed_elsewhere(
    plugin: Any, window: _Window
) -> None:
    _open(plugin, window)
    _delete_over_mcp(plugin, 0)
    plugin.session.add_configured_connection(_NEW_ONE)
    window.ok()
    assert plugin.session.configured_connections == [_SITE, _SHOP, _NEW_ONE]


def test_cancel_keeps_what_was_changed_elsewhere(plugin: Any, window: _Window) -> None:
    _open(plugin, window)
    window.click(_DELETE)
    _over_mcp(plugin, 0, port=4000)
    window.close("cancel")
    assert plugin.session.configured_connections[0] == replace(_HOME, port=4000)


@pytest.mark.parametrize("then", ["ok", "cancel", "delete"])
def test_the_same_entry_changed_in_both_places_is_said_before_it_is_stored(
    plugin: Any, window: _Window, then: str
) -> None:
    _open(plugin, window)
    window.choose(_SITE, 1)
    window.enter(_NAME, "Mine")
    window.choose(_HOME, 0)
    _over_mcp(plugin, 1, host="192.0.2.70")
    mine, theirs = replace(_SITE, name="Mine"), replace(_SITE, host="192.0.2.70")
    window.ok()
    assert plugin.session.configured_connections == [_HOME, theirs, _SHOP]
    said = S.CONFIGURED_CHANGED_ELSEWHERE.format(
        mine=connection_label(mine), theirs=connection_label(theirs)
    )
    assert window.texts == [said]
    # The entry meant is the chosen one.
    assert plugin._configured_dialog.selected == 1
    window.frames(10)
    if then == "ok":
        window.ok()
        assert plugin.session.configured_connections == [_HOME, mine, _SHOP]
    elif then == "cancel":
        window.close("cancel")
        assert plugin.session.configured_connections == [_HOME, theirs, _SHOP]
    else:
        window.click(_DELETE)
        assert window.texts == []
        window.frames(10)
        window.ok()
        assert plugin.session.configured_connections == [_HOME, _SHOP]
    assert not plugin._configured_dialog.is_open
    # Opened again nothing is left of it.
    _open(plugin, window)
    assert window.texts == []


def test_an_entry_changed_again_while_its_conflict_is_shown_is_said_again(
    plugin: Any, window: _Window
) -> None:
    _open(plugin, window)
    window.enter(_NAME, "Mine")
    _over_mcp(plugin, 0, port=4000)
    window.ok()
    window.frames(10)
    _over_mcp(plugin, 0, port=4001)
    window.ok()
    assert plugin._configured_dialog.is_open
    ((text),) = window.texts
    assert ":4001" in text
    window.frames(10)
    window.ok()
    assert plugin.session.configured_connections == [
        replace(_HOME, name="Mine"),
        _SITE,
        _SHOP,
    ]


def test_an_entry_changed_here_and_deleted_elsewhere(
    plugin: Any, window: _Window
) -> None:
    _open(plugin, window)
    window.enter(_NAME, "Mine")
    _delete_over_mcp(plugin, 0)
    window.ok()
    mine = replace(_HOME, name="Mine")
    assert plugin.session.configured_connections == [_SITE, _SHOP]
    assert window.texts == [
        S.CONFIGURED_DELETED_ELSEWHERE.format(mine=connection_label(mine))
    ]
    window.frames(10)
    window.ok()
    assert plugin.session.configured_connections == [_SITE, _SHOP, mine]


def test_an_entry_deleted_here_and_changed_elsewhere_is_listed_again(
    plugin: Any, window: _Window, project: ProjectService
) -> None:
    plugin.session.set_project_connection(_HOME)
    _open(plugin, window)
    window.click(_DELETE)
    _over_mcp(plugin, 0, port=4000)
    theirs = replace(_HOME, port=4000)
    before = len(project.history())
    window.ok()
    assert window.texts == [
        S.CONFIGURED_LISTED_AGAIN.format(theirs=connection_label(theirs))
    ]
    window.frames(10)
    window.ok()
    assert plugin.session.configured_connections == [theirs, _SITE, _SHOP]
    # It is the project's connection as before.
    assert _bus(project) == theirs.to_parameter()
    assert len(project.history()) == before


@pytest.mark.parametrize("change", ["entry", "another", "none", "deleted", "foreign"])
def test_the_project_connection_set_elsewhere_is_kept(
    plugin: Any, window: _Window, project: ProjectService, change: str
) -> None:
    plugin.session.set_project_connection(_HOME)
    _open(plugin, window)
    # An entry of its own is changed here, not the choice of the project's connection.
    window.choose(_SITE, 1)
    window.enter(_NAME, "Mine")
    if change == "entry":
        _over_mcp(plugin, 0, port=4000)
    elif change == "another":
        plugin.session.set_project_connection(_SHOP)
    elif change == "none":
        plugin.session.set_project_connection(None)
    elif change == "deleted":
        _delete_over_mcp(plugin, 0)
    else:
        plugin.session.set_project_connection(_NEW_ONE)
    bus, before = _bus(project), len(project.history())
    window.ok()
    assert not plugin._configured_dialog.is_open
    assert replace(_SITE, name="Mine") in plugin.session.configured_connections
    assert _bus(project) == bus
    assert len(project.history()) == before


def test_another_project_connection_set_elsewhere_outlasts_a_change_of_the_old_one(
    plugin: Any, window: _Window, project: ProjectService
) -> None:
    plugin.session.set_project_connection(_HOME)
    _open(plugin, window)
    window.enter(_NAME, "Mine")
    plugin.session.set_project_connection(_SHOP)
    before = len(project.history())
    window.ok()
    assert plugin.session.configured_connections == [
        replace(_HOME, name="Mine"),
        _SITE,
        _SHOP,
    ]
    assert _bus(project) == _SHOP.to_parameter()
    assert len(project.history()) == before


def test_a_changed_project_connection_is_not_set_in_another_project(
    plugin: Any, window: _Window, project: ProjectService, tmp_path: Path
) -> None:
    plugin.session.set_project_connection(_HOME)
    _open(plugin, window)
    window.enter(_NAME, "Mine")
    project.new(tmp_path / "other.xknx")
    window.ok()
    assert plugin.session.configured_connections == [
        replace(_HOME, name="Mine"),
        _SITE,
        _SHOP,
    ]
    assert _bus(project) is None
    assert plugin.warnings == [S.CONFIGURED_PROJECT_CHANGED]


def test_the_project_connection_chosen_here_is_set_on_ok(
    plugin: Any, window: _Window, project: ProjectService
) -> None:
    plugin.session.set_project_connection(_HOME)
    _open(plugin, window)
    window.choose(_SITE, 1)
    window.click(S.CONFIGURED_USE_AS_PROJECT)
    # Changed elsewhere meanwhile: the entry as it is now becomes the project's connection.
    _over_mcp(plugin, 1, port=4000)
    window.ok()
    assert _bus(project) == replace(_SITE, port=4000).to_parameter()


def test_the_chosen_project_connection_deleted_elsewhere_is_said(
    plugin: Any, window: _Window, project: ProjectService
) -> None:
    _open(plugin, window)
    window.click(S.CONFIGURED_USE_AS_PROJECT)
    _delete_over_mcp(plugin, 0)
    window.ok()
    assert _bus(project) is None
    assert window.texts == [
        S.CONFIGURED_DELETED_ELSEWHERE.format(mine=connection_label(_HOME))
    ]
    window.frames(10)
    window.ok()
    assert plugin.session.configured_connections == [_SITE, _SHOP, _HOME]
    assert _bus(project) == _HOME.to_parameter()


def test_the_same_connection_added_in_both_places_is_there_once(
    plugin: Any, window: _Window, project: ProjectService
) -> None:
    _open(plugin, window)
    window.click(_NEW)
    window.enter(_NAME, "New")
    window.enter(_HOST, _NEW_ONE.host)
    window.click(S.CONFIGURED_USE_AS_PROJECT)
    plugin.session.add_configured_connection(_NEW_ONE)
    window.ok()
    assert plugin.session.configured_connections == [*_ALL, _NEW_ONE]
    assert _bus(project) == _NEW_ONE.to_parameter()


# --- an IPv6 address stored by an earlier version ------------------------------------------


@pytest.mark.parametrize("way", ["correct", "delete"])
def test_a_stored_ipv6_address_opens_and_is_corrected_or_deleted(
    plugin: Any, window: _Window, project: ProjectService, way: str
) -> None:
    old = ConfiguredConnection("Old", "fe80::1", 3700)
    plugin.session.set_configured_connections([old, _HOME])
    plugin.session.set_project_connection(old)
    plugin.session._configured = ()
    plugin.session._load_saved_settings()
    assert plugin.session.configured_connections == [old, _HOME]
    _open(plugin, window)
    assert window.texts == [M.CONFIGURED_HOST_IPV6]
    window.ok()
    assert plugin._configured_dialog.is_open
    if way == "correct":
        window.enter(_HOST, "192.0.2.80")
        window.ok()
        new = replace(old, host="192.0.2.80")
        assert plugin.session.configured_connections == [new, _HOME]
        assert _bus(project) == new.to_parameter()
    else:
        window.click(_DELETE)
        window.frames(10)
        window.ok()
        assert plugin.session.configured_connections == [_HOME]
        assert _bus(project) is None


# --- the next connection -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("index", "address", "transport"),
    [
        (0, ("192.0.2.1", 3671), ConnectionType.TUNNELING),
        (1, ("192.0.2.2", 3700), ConnectionType.TUNNELING),
        (2, ("shop.example.com", 3671), ConnectionType.TUNNELING_TCP),
    ],
)
async def test_the_next_connection_goes_to_the_one_chosen_in_the_menu(
    plugin: Any,
    window: _Window,
    monkeypatch: pytest.MonkeyPatch,
    index: int,
    address: tuple[str, int],
    transport: ConnectionType,
) -> None:
    configs: list[Any] = []
    asked: list[tuple[str, int]] = []

    async def describe(host: str, port: int) -> Any:
        asked.append((host, port))
        raise OSError("no network in tests")

    def interface(*, connection_config: Any, **_kwargs: Any) -> Any:
        configs.append(connection_config)
        raise OSError("no network in tests")

    async def on_main_thread(call: Callable[[], Any]) -> Any:
        return call()

    monkeypatch.setattr(session_module, "request_description", describe)
    monkeypatch.setattr(session_module, "ObservableKNXIPInterfaceThreaded", interface)
    plugin.session._on_main_thread = on_main_thread
    # Another interface was used before.
    plugin.session._controller_ip = "192.0.2.200:3999"
    plugin.session._connection_type = ConnectionType.ROUTING
    plugin.session._scanning = True

    def menu() -> None:
        imgui.set_next_window_size(imgui.ImVec2(500, 600))
        imgui.begin("Gateway")
        plugin._render_gateway_picker()
        imgui.end()

    window.render = menu
    window.frames()
    label = f"{connection_label(_ALL[index])}##configured_{index}"
    x, y = window.items[label]
    window.render = lambda: menu() if plugin.session.state.can_connect else None
    window.click_at(x, y)
    # Asking an interface what it offers, for the menu, is no connection.
    connecting = [c for c in plugin.started if c.__name__ == "_connect_async"]
    for other in plugin.started:
        if other not in connecting:
            other.close()
    assert len(connecting) == 1
    await connecting[0]
    assert asked == [address]
    (config,) = configs
    assert (config.gateway_ip, config.gateway_port) == address
    assert config.connection_type == transport
    assert bool(config.route_back) is _ALL[index].use_nat
